#!/usr/bin/env python3
"""W3 incremental KB ingest: feed new reports through the full GraphRAG pipeline per document.

The P0-P4 phase scripts rebuild the whole DB from scratch (`DELETE FROM document` / `chunk` / ...).
This driver does the same work one document at a time so new reports can be added without touching
existing rows. It reuses the phase modules' pure functions (p0_5, p1_section.sectionize,
sec_sectioner.section_rows, p1_chunk.chunk_seg/normalize, p3_tag, p4b_gold.scope_sql,
p4c_pack.pack_rows/pack_record/enrich, p4b_run.make_job, runner.Runner, p4c_gate.gate_pack,
p5_build.build_rows) rather than reimplementing any of them.

Pipeline per document:
  1. document row   (p0_5 rules: INPUTS, skip rules, resolve_date, broker_route, sec_doc_type)
  2. section rows   (p1_section.sectionize for non-SEC; sec_sectioner.section_rows for sec_10k/20f)
  3. chunk+sentence (p1_chunk.chunk_seg; dedup by norm_sha against the DB's existing first_by_norm)
  4. entity tag     (p3_tag.load_patterns once; tag_chunk per chunk)
  5. pack+extract   (p4b_gold.scope_sql filtered to new docs; pack via p4c_pack; run via Runner
                     on the AMD key pool restricted to keys 6/7, DeepSeek-V4-Flash)
  6. gate+insert    (p4c_gate.gate_pack; p5_build per-chunk DELETE+INSERT edge/event/claim/event_role/
                     record_txn + provision_new_entities)
  7. vec append     (embed new distinct norm_shas, append shard; link chunk.vec_row)
  8. FTS rebuild    (p4a_index is full-rebuild only - run after batch)
  9. P6 month rebuild (p6_summary --month-from for touched months)
Idempotent/resumable via the `ingest_journal` table (doc_id, status, at).

Hard constraints:
  - Develop/test against `kb/state/_t6/kb.duckdb` only; NEVER write `kb/state/kb.duckdb`.
  - AMD keys 6 and 7 only (AMD_TOKENLAB_API_KEY_6/_7), DeepSeek-V4-Flash.
  - llm_runner.chat sends no User-Agent; patch it to `shipping-kb/1.0`.
  - 20 req/min per key; stop if budget nearly spent; retry 429/5xx (Runner already does).
  - No git operations. Never print/commit keys.

Usage:
  python -m kb.ingest_weekly --db kb/state/_t6/kb.duckdb --since 2026-11-07 --limit 2   # smoke
  python -m kb.ingest_weekly --db kb/state/_t6/kb.duckdb --since 2026-11-07             # full
  python -m kb.ingest_weekly --db kb/state/_t6/kb.duckdb --vec-append                   # vec shard+merge
  python -m kb.ingest_weekly --db kb/state/_t6/kb.duckdb --fts                         # FTS rebuild
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

KB = Path(__file__).resolve().parent
sys.path.insert(0, str(KB))
ROOT = KB.parent

import p0_5_normalise as P05      # noqa: E402
import p1_section as P1          # noqa: E402
import p1_chunk as C1            # noqa: E402
import p3_tag as P3              # noqa: E402
import p4c_pack as P4P           # noqa: E402
import p4c_gate as P4G           # noqa: E402
import p4b_run as B              # noqa: E402
import p4b_gold as GOLD          # noqa: E402
import runner as R               # noqa: E402
import llm_runner as LR          # noqa: E402
import sec_sectioner as SS       # noqa: E402
import p5_build as P5            # noqa: E402

DB = KB / "state" / "kb.duckdb"
REPORTS = KB / "reports"

W3_PASS = "p4c_w3"
W3_CAP = 5.0
W3_MODEL = "DeepSeek-V4-Flash"
KEY_NAMES = tuple(f"AMD_TOKENLAB_API_KEY_{k.strip()}" for k in
                  os.environ.get("INGEST_KEYS", "9,10,8").split(",") if k.strip())
# Token Lab allows at most 4 concurrent requests per key; keep total below 4 x len(KEY_NAMES).
INGEST_CONC = int(os.environ.get("INGEST_CONC", "12"))
RATE_PER_MIN = 60    # 20/min per key x 3 keys
STOP_BUDGET_USD = 0.5


# --------------------------------------------------------------------------- key pinning
def _pin_amd_keys() -> None:
    """Restrict the AMD Token Lab key pool to the live keys 9/10/8 (W3 hard constraint).

    `llm_runner.load_key` builds the pool by calling `_ref(f"AMD_TOKENLAB_API_KEY_{i}")` for
    i in 1..9. Monkeypatching `_ref` to return "" for every pool member except the live ones
    makes the pool exactly [key9, key10, key8]; the module already rotates through pool members
    and re-reads on every auth failure, so all keys get used and a 401 on one rotates to another.
    _9/_10 are top-level YAML entries; _8 is under refs — read both locations.
    """
    import yaml
    cred = yaml.safe_load(Path(os.path.expanduser("~/.dsh/.credentials.yaml")).read_text(encoding="utf-8")) or {}
    refs = cred.get("refs") or {}
    wanted = {k: (refs.get(k) or cred.get(k)) for k in KEY_NAMES if (refs.get(k) or cred.get(k))}
    if len(wanted) < 2:
        raise SystemExit(f"need >=2 of {KEY_NAMES} in ~/.dsh/.credentials.yaml (found {len(wanted)})")

    orig = LR._ref
    KEY_SRC = "AMD_TOKENLAB_API_KEY"

    def _ref(name: str) -> str:
        if name.startswith(KEY_SRC + "_"):
            return wanted.get(name) or ""
        return orig(name)

    LR._ref = _ref


def _patch_user_agent() -> None:
    """W3 mandates `User-Agent: shipping-kb/1.0`; llm_runner.chat sends none.

    urllib.request.Request is looked up as a global in llm_runner.chat, so swapping the
    class attribute on the shared urllib module makes every outbound call carry the header.
    """
    import urllib.request
    orig_request = urllib.request.Request

    class _UARequest(orig_request):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.add_unredirected_header("User-Agent", "shipping-kb/1.0")

    urllib.request.Request = _UARequest


# --------------------------------------------------------------------------- journal
JOURNAL_DDL = """
CREATE TABLE IF NOT EXISTS ingest_journal (
  doc_id VARCHAR PRIMARY KEY,
  status VARCHAR NOT NULL,
  ingested_at TIMESTAMP DEFAULT now(),
  error VARCHAR,
  chunks INT, claims INT, events INT, edges INT);
"""


def journal_done(con: duckdb.DuckDBPyConnection, doc_id: str) -> bool:
    try:
        r = con.execute("SELECT status FROM ingest_journal WHERE doc_id=?", [doc_id]).fetchone()
        return bool(r and r[0] == "ok")
    except Exception:
        return False


def journal_mark(con: duckdb.DuckDBPyConnection, doc_id: str, status: str, error: str = None,
                 counts: dict | None = None) -> None:
    c = counts or {}
    con.execute(
        "INSERT INTO ingest_journal (doc_id, status, ingested_at, error, chunks, claims, events, edges) "
        "VALUES (?,?,now(),?,?,?,?,?) "
        "ON CONFLICT(doc_id) DO UPDATE SET status=excluded.status, ingested_at=excluded.ingested_at, "
        "error=excluded.error, chunks=excluded.chunks, claims=excluded.claims, "
        "events=excluded.events, edges=excluded.edges",
        [doc_id, status, error, int(c.get("chunks") or 0), int(c.get("claims") or 0),
         int(c.get("events") or 0), int(c.get("edges") or 0)])
    con.commit()


# --------------------------------------------------------------------------- detect
def detect_new(con: duckdb.DuckDBPyConnection, since: str | None = None,
               only_ids: set[str] | None = None) -> list[dict]:
    """New-by-content-hash docs in p0_5 scope, optionally filtered by published_at >= since.

    With `only_ids`, return exactly those docs even if already in `document` (repair mode).
    Returns list of dicts shaped like p0_5 document rows plus the absolute path.
    """
    have = set(r[0] for r in con.execute("SELECT doc_id FROM document").fetchall())
    # doc_id hashes the raw bytes, and git checks the same .md out with CRLF on the Windows
    # laptop but LF on the Linux runner: match either line-ending form, and treat an already
    # ingested path as present (document.path is unique; re-inserting it aborts the batch).
    have_paths = set() if only_ids is not None else         set(r[0] for r in con.execute("SELECT path FROM document WHERE path IS NOT NULL").fetchall())
    if only_ids is not None:
        have = have - set(only_ids)
    out = []
    for kind, base in P05.INPUTS:
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.md")):
            rel = p.relative_to(base)
            relp = p.relative_to(ROOT).as_posix()
            if kind == "broker":
                if rel.parts[0] in P05.SKIP_BROKER_TOP:
                    continue
                if any(relp == s or relp.startswith(s + "/") for s in P05.SKIP_BROKER_PATH):
                    continue
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            if relp in have_paths:
                continue
            doc_id = P05.sha256_bytes(raw)[:16]
            lf = raw.replace(b"\r\n", b"\n")
            alt_ids = {P05.sha256_bytes(lf)[:16], P05.sha256_bytes(lf.replace(b"\n", b"\r\n"))[:16]}
            if only_ids is None and (doc_id in have or alt_ids & have):
                continue
            if only_ids is not None and doc_id not in only_ids:
                continue
            text = raw.decode("utf-8", errors="replace")
            fm = P05.frontmatter(text)
            body = P05.body_of(text, bool(fm))
            folder_year = next((c for c in rel.parts if c.isdigit() and len(c) == 4), "")
            if kind == "reference":
                slug = p.stem
                yr = fm.get("year", "")
                if str(yr).isdigit():
                    pub_date, dsrc = f"{int(yr):04d}-01-01", "frontmatter"
                else:
                    pub_date, dsrc = f"{P05.BOOK_YEARS.get(slug, 0):04d}-01-01", "registry"
                if pub_date == "0000-01-01":
                    pub_date, dsrc = "1970-01-01", "registry"
                publisher = fm.get("publisher") or "Reference Literature"
                doc_type = "book"
                title = fm.get("title")
                src, source_sha = None, None
                company_id = None
            elif kind == "sec":
                pub_date, dsrc = P05.resolve_date(fm, "", p.name, folder_year)
                if not pub_date:
                    pub_date, dsrc = folder_year + "-01-01", "folder"
                publisher = fm.get("company_name") or p.parent.parent.name
                doc_type = P05.sec_doc_type(fm.get("form", ""))
                title = fm.get("company_name") or fm.get("ticker")
                src = fm.get("source_file")
                source_sha = None
                company_id = fm.get("ticker")
            else:
                pub_date, dsrc = P05.resolve_date(fm, body, p.name, folder_year)
                if not pub_date:
                    pub_date, dsrc = folder_year + "-01-01", "folder"
                publisher, doc_type = P05.broker_route(rel, fm)
                title = fm.get("title")
                src = fm.get("source_file", "")
                if not src and fm.get("local_pdf"):
                    src = (p.parent / fm["local_pdf"]).resolve().relative_to(ROOT.resolve()).as_posix()
                source_sha = fm.get("source_sha256") or None
                company_id = None
            if since and pub_date and pub_date < since:
                continue
            if not pub_date:
                continue
            out.append({
                "doc_id": doc_id, "path": relp, "source_file": src, "source_sha256": source_sha,
                "publisher_id": publisher, "doc_type": doc_type, "title": title,
                "published_at": pub_date, "date_source": dsrc, "period_from": None,
                "period_to": None, "company_id": company_id,
                "public_ok": False if doc_type == "book" else True,
                "frontmatter": json.dumps(fm), "parser_version": fm.get("parser_version"),
                "abs": str(p),
            })
    return out


# --------------------------------------------------------------------------- per-doc phases
def insert_document(con: duckdb.DuckDBPyConnection, d: dict) -> None:
    con.execute(
        "INSERT INTO document (doc_id, path, source_file, source_sha256, publisher_id, doc_type,"
        " title, published_at, date_source, period_from, period_to, company_id, public_ok,"
        " frontmatter, parser_version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(doc_id) DO NOTHING",
        [d["doc_id"], d["path"], d.get("source_file"), d.get("source_sha256"), d["publisher_id"],
         d["doc_type"], d.get("title"), d["published_at"], d["date_source"], d.get("period_from"),
         d.get("period_to"), d.get("company_id"), d.get("public_ok", True), d["frontmatter"],
         d.get("parser_version")])
    con.commit()


def section_rows_for(d: dict) -> list[dict]:
    """Section dicts for one doc, matching the phase builders' shapes (section_id filled)."""
    text = Path(d["abs"]).read_text(encoding="utf-8", errors="replace")
    if d["doc_type"] in ("sec_10k", "sec_20f"):
        items = list(SS.merged_items(text))
        if not items:
            return []
        rows = SS.section_rows(d["doc_id"], text, items)
    else:
        p1_secs = P1.sectionize(d["doc_id"], d["doc_type"], d.get("title"), text)
        rows = [{
            "section_id": None, "doc_id": d["doc_id"], "ord": i,
            "heading_path": s.heading_path, "kind": s.kind, "sec_item": s.sec_item,
            "sha256": C1.sha256_hex(s.seg.encode("utf-8", errors="replace")),
            "tokens": len(re.findall(r"\S+", s.seg)),
        } for i, s in enumerate(p1_secs)]
    for r in rows:
        r["section_id"] = C1.sha256_hex(f"{d['doc_id']}|{r['ord']}".encode())[:32]
    return rows


def insert_sections(con: duckdb.DuckDBPyConnection, doc_id: str, secs: list[dict]) -> None:
    con.execute("DELETE FROM section WHERE doc_id=?", [doc_id])
    if not secs:
        return
    con.executemany(
        "INSERT INTO section (section_id, doc_id, ord, heading_path, kind, sec_item, sha256, tokens)"
        " VALUES (?,?,?,?,?,?,?,?)",
        [[s["section_id"], s["doc_id"], s["ord"], s["heading_path"], s["kind"], s["sec_item"],
          s["sha256"], s["tokens"]] for s in secs])
    con.commit()


def chunk_rows_for(con: duckdb.DuckDBPyConnection, d: dict, secs: list[dict],
                   first_by_norm: dict[str, str]) -> tuple[list[list], list[list], Counter]:
    """Chunk+sentence rows for one doc (p1_chunk logic per doc, idempotent delete first)."""
    text = Path(d["abs"]).read_text(encoding="utf-8", errors="replace")
    segs = C1.segs_for_doc(d["doc_type"], d.get("title"), text)
    if len(segs) != len(secs):
        raise ValueError(f"seg_mismatch {len(segs)} vs {len(secs)}")
    rows, sents, stats = [], [], Counter()
    for (section_id, sord, heading_path, skind, sec_item), seg in zip(
            [(s["section_id"], s["ord"], s["heading_path"], s["kind"], s["sec_item"]) for s in secs],
            segs):
        for ck, (kind, body) in enumerate(C1.chunk_seg(seg)):
            cid = C1.sha256_hex(f"{d['doc_id']}|{section_id}|{ck}".encode())[:32]
            toks = C1.num_tokens(body)
            nsha = C1.sha256_hex(C1.normalize(body).encode("utf-8"))
            is_dup = first_by_norm.get(nsha)
            if is_dup == cid:  # re-ingest of an existing doc: a chunk is never a duplicate of itself
                is_dup = None
            extract = is_dup is None
            if is_dup is None:
                first_by_norm[nsha] = cid
            else:
                stats["dups"] += 1
            prefix = C1.context_prefix(d["publisher_id"], d.get("title"), d["published_at"],
                                       heading_path, sec_item)
            rows.append([cid, d["doc_id"], section_id, ck, kind, prefix, body, toks,
                         C1.sha256_hex(body.encode("utf-8", errors="replace")), nsha,
                         is_dup, [], None, extract])
            if kind == "prose":
                for sid, (a, b) in enumerate(C1.split_sentences(body)):
                    sents.append([cid, sid, a, b])
            stats["chunks"] += 1
            stats["extract"] += int(extract)
    return rows, sents, stats


def insert_chunks(con: duckdb.DuckDBPyConnection, chunk_rows: list[list],
                  sent_rows: list[list], tags: dict[str, list[str]]) -> None:
    if not chunk_rows:
        return
    doc_id = chunk_rows[0][1]
    # Delete sentences before chunks: the sentence delete needs the chunk ids still present.
    con.execute("DELETE FROM sentence WHERE chunk_id IN (SELECT chunk_id FROM chunk WHERE doc_id=?)",
                [doc_id])
    con.execute("DELETE FROM chunk WHERE doc_id=?", [doc_id])
    for row in chunk_rows:
        if row[0] in tags:
            row[11] = tags[row[0]]
    con.executemany(
        "INSERT INTO chunk (chunk_id, doc_id, section_id, ord, kind, context_prefix, body,"
        " tokens, sha256, norm_sha, is_duplicate_of, entity_ids, vec_row, extract)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", chunk_rows)
    if sent_rows:
        con.executemany(
            "INSERT INTO sentence (chunk_id, sid, start_char, end_char) VALUES (?,?,?,?)", sent_rows)
    con.commit()


def tag_doc_chunks(con: duckdb.DuckDBPyConnection, chunk_rows: list[list], ac, pattern_by_id,
                   attrs_by_eid, imo_to_eid) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    stats: Counter = Counter()
    for row in chunk_rows:
        if row[4] != "prose":
            continue
        tags = P3.tag_chunk(row[6] or "", ac, pattern_by_id, attrs_by_eid, imo_to_eid, stats)
        if tags:
            out[row[0]] = tags
    return out


# --------------------------------------------------------------------------- pack + extract
def extract_scope_rows(con: duckdb.DuckDBPyConnection, doc_ids: list[str]) -> list[dict]:
    if not doc_ids:
        return []
    marks = ",".join("?" * len(doc_ids))
    sql = GOLD.scope_sql() + f" AND c.doc_id IN ({marks}) ORDER BY c.doc_id, c.ord"
    cols = ["chunk_id", "doc_id", "ord", "tokens", "n_ent", "doc_type", "publisher",
            "published_at", "title", "year", "section_class", "sec_item"]
    out = []
    for r in con.execute(sql, doc_ids).fetchall():
        d = dict(zip(cols, r))
        d["tokens"] = int(d["tokens"] or 0)
        d["ord"] = int(d["ord"] or 0)
        d["year"] = int(d["year"]) if d["year"] is not None else None
        out.append(d)
    return out


def pack_for_docs(con: duckdb.DuckDBPyConnection, doc_ids: list[str]) -> list[dict]:
    rows = extract_scope_rows(con, doc_ids)
    groups = P4P.pack_rows(rows)
    packs = [P4P.pack_record(i, g) for i, g in enumerate(groups)]
    return P4P.enrich(con, packs)


def make_runner(cap: float = W3_CAP) -> R.Runner:
    modes = B.load_modes()
    mode = modes.get(W3_MODEL, "json_object")
    runner = R.Runner(W3_PASS, B.PROMPT_VERSION, cap, start=INGEST_CONC, ceiling=INGEST_CONC,
                      rate_per_min=RATE_PER_MIN, timeout_s=180,
                      attempts=int(os.environ.get("INGEST_ATTEMPTS", "5")))
    return runner


def run_extraction(packs: list[dict], cap: float = W3_CAP) -> dict:
    """Run LLM extraction for the packs on AMD keys 6/7, DeepSeek-V4-Flash.

    Uses pass `p4c_w3` (separate budget from the bulk pass). Returns runner stats.
    """
    modes = B.load_modes()
    mode = modes.get(W3_MODEL, "json_object")
    runner = make_runner(cap)
    jobs = [B.make_job(W3_PASS, W3_MODEL, mode, p) for p in packs]
    results = runner.run(jobs)
    ok = sum(1 for r in results.values() if r.get("status") == "ok")
    err = sum(1 for r in results.values() if r.get("status") in ("error", "fatal"))
    cached = runner.stats["cached"]
    return {"pass": W3_PASS, "model": W3_MODEL, "mode": mode, "packs": len(packs),
            "jobs": len(jobs), "ok": ok, "cached": cached, "errors": err,
            "retries": runner.stats["retries"], "cost": runner.stats["cost"],
            "in_tok": runner.stats["in_tok"], "out_tok": runner.stats["out_tok"]}


def gate_packs(packs: list[dict]) -> list[dict]:
    """Gate each pack's stored raw; return one flat list of gated chunk rows."""
    modes = B.load_modes()
    mode = modes.get(W3_MODEL, "json_object")
    out = []
    for pack in packs:
        res = P4G.gate_pack(pack, W3_PASS, W3_MODEL, mode)
        for cid, ch in res["chunks"].items():
            row = dict(ch)
            row["_pass"] = W3_PASS
            out.append(row)
    return out


def insert_gated(con: duckdb.DuckDBPyConnection, gated: list[dict]) -> dict:
    """p5_build per-chunk insert path for the gated rows (idempotent: delete then insert)."""
    if not gated:
        return {"edge": 0, "event": 0, "claim": 0, "event_role": 0, "record_txn": 0,
                "drops": {}, "provisioned": 0, "chunks": 0}
    stats: Counter = Counter()
    drops: Counter = Counter()
    inserts: Counter = Counter()
    provisioned = 0
    known = {r[0] for r in con.execute("SELECT entity_id FROM entity").fetchall()}
    picked = {g["chunk_id"]: g for g in gated}
    cids = list(picked)
    for i in range(0, len(cids), P5.BATCH):
        batch_ids = cids[i:i + P5.BATCH]
        rows = [picked[c] for c in batch_ids]
        sents = P5.chunk_sentences(con, batch_ids)
        prov = P5.provision_new_entities(con, rows)
        provisioned += len(prov)
        known |= set(prov)
        refs: set[str] = set()
        for row in rows:
            for kind in P5.KINDS:
                for rec in (row.get("kept") or {}).get(kind) or []:
                    refs |= set(P5.record_refs(kind, rec))
        resolved = P5.resolve_refs(con, refs)
        known |= set(P5.entity_map(con, set(resolved.values())))
        built, d = P5.build_rows(rows, sents, resolved, known)
        rows_out = built["rows"]
        pub_by_chunk = {r["chunk_id"]: P5.as_date(r.get("published_at")) for r in rows}
        published_by_record = {rid: pub_by_chunk.get(cid) for _kind, rid, cid, _refs in built["record_refs"]}
        ph = ",".join("?" * len(batch_ids))
        con.execute(f"DELETE FROM edge WHERE chunk_id IN ({ph})", batch_ids)
        con.execute(f"DELETE FROM event WHERE chunk_id IN ({ph})", batch_ids)
        con.execute(f"DELETE FROM claim WHERE chunk_id IN ({ph})", batch_ids)
        con.execute(f"DELETE FROM record_txn WHERE chunk_id IN ({ph})", batch_ids)
        if rows_out["event"]:
            eids = [r[0] for r in rows_out["event"]]
            eph = ",".join("?" * len(eids))
            con.execute(f"DELETE FROM event_role WHERE event_id IN ({eph})", eids)
        if rows_out["edge"]:
            con.executemany("INSERT OR IGNORE INTO edge VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows_out["edge"])
        if rows_out["event"]:
            con.executemany("INSERT OR IGNORE INTO event VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows_out["event"])
        if rows_out["event_role"]:
            con.executemany("INSERT INTO event_role VALUES (?,?,?)", list(dict.fromkeys(tuple(r) for r in rows_out["event_role"])))
        if rows_out["claim"]:
            con.executemany("INSERT OR IGNORE INTO claim VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows_out["claim"])
        ents: set[str] = set()
        for _kind, _rid, _cid, refs_ in built["record_refs"]:
            ents |= refs_
        txns = P5.txn_index(con, ents)
        links = P5.attach_transactions(con, built["record_refs"], txns, published_by_record)
        inserts["edge"] += len(rows_out["edge"])
        inserts["event"] += len(rows_out["event"])
        inserts["claim"] += len(rows_out["claim"])
        inserts["event_role"] += len(rows_out["event_role"])
        inserts["record_txn"] += links
        drops.update(d)
        con.commit()
    return {"edge": inserts["edge"], "event": inserts["event"], "claim": inserts["claim"],
            "event_role": inserts["event_role"], "record_txn": inserts["record_txn"],
            "drops": dict(drops), "provisioned": provisioned, "chunks": len(cids)}


# --------------------------------------------------------------------------- rules (W16, no LLM)
def resolve_extractor(requested: str | None) -> str:
    """`--extractor` value, overridden by env KB_EXTRACTOR; one of rules|llm|auto (default auto)."""
    mode = (os.environ.get("KB_EXTRACTOR") or requested or "auto").strip().lower()
    if mode not in ("rules", "llm", "auto"):
        raise SystemExit(f"--extractor / KB_EXTRACTOR must be rules|llm|auto, got {mode!r}")
    return mode


def llm_key_works() -> bool:
    """True only if a pinned AMD key answers a 4-token probe (auto mode runs the LLM only then)."""
    try:
        _pin_amd_keys()
        _patch_user_agent()
        LR.chat(W3_MODEL, [{"role": "user", "content": "ok"}], max_tokens=4, timeout_s=30)
        return True
    except BaseException as exc:  # noqa: BLE001 - SystemExit from key pinning counts as "no key"
        print(f"[extractor] LLM probe failed ({type(exc).__name__}); using rules only", flush=True)
        return False


_LINKER = None


def rules_extract(con: duckdb.DuckDBPyConnection, d: dict, chunk_rows: list[list], sent_rows: list[list],
                  secs: list[dict]) -> dict:
    """Deterministic extraction for one document; see kb/extract_rules. Returns {observations, gated, ...}."""
    global _LINKER
    from extract_rules import extract_doc
    from extract_rules.linker import Linker
    if _LINKER is None:
        _LINKER = Linker.from_con(con)
    heading = {s["section_id"]: s["heading_path"] for s in secs}
    sents: dict[str, list] = defaultdict(list)
    for cid, sid, a, b in sent_rows:
        sents[cid].append((sid, a, b))
    chunks = [{"chunk_id": r[0], "ord": r[3], "kind": r[4], "body": r[6], "extract": bool(r[13]),
               "heading_path": heading.get(r[2]) or "", "sentences": sents.get(r[0], [])} for r in chunk_rows]
    doc = {"doc_id": d["doc_id"], "publisher_id": d["publisher_id"], "doc_type": d["doc_type"],
           "published_at": d["published_at"], "title": d.get("title")}
    return extract_doc(doc, chunks, _LINKER, strict=False)


_CI_COVERED: dict[str, bool] = {}


def ci_covers(con: duckdb.DuckDBPyConnection, publisher_id: str) -> bool:
    """True when the CI table parsers already feed this publisher's observations (non-rules method).

    Rule observations for such a publisher would sit beside the curated CI series as a second,
    lower-precision copy of the same printed cells (W16 eval: precision 0.71 on covered tables), so
    they are skipped; claims/events/edges from the rules still go in.
    """
    if publisher_id not in _CI_COVERED:
        _CI_COVERED[publisher_id] = con.execute(
            "SELECT 1 FROM observation o JOIN document d USING (doc_id) WHERE d.publisher_id = ? "
            "AND coalesce(o.method, '') NOT LIKE 'rules:%' LIMIT 1", [publisher_id]).fetchone() is not None
    return _CI_COVERED[publisher_id]


def insert_observations(con: duckdb.DuckDBPyConnection, doc_id: str, obs: list[dict],
                        publisher_id: str | None = None) -> int:
    """Rule observations -> series + observation rows (idempotent per doc; method `rules:*`)."""
    con.execute("DELETE FROM observation WHERE doc_id=? AND method LIKE 'rules:%'", [doc_id])
    if not obs or (publisher_id and ci_covers(con, publisher_id)):
        return 0
    series = {}
    for o in obs:
        series.setdefault(o["series_id"], (o["series_id"], o["series_key"], o["unit"], None, None, None, None,
                                           o["method"], json.dumps({"mode": "rules", "provenance": o["provenance"],
                                                                    "measurement": o["measurement"],
                                                                    "entity_signature": o["entity"]})))
    con.executemany("INSERT INTO series (series_id, name, unit, currency, basis, frequency, entity_ids, source_csv,"
                    " definition) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING", list(series.values()))
    rows = []
    for o in obs:
        oid = int(hashlib.sha256(f"{o['doc_id']}|{o['chunk_id']}|{o['row_ord']}|{o['col_ord']}".encode())
                  .hexdigest()[:15], 16)
        rows.append([oid, o["series_id"], o["period_from"], o["period_to"], o["value"], o["unit"], o["raw_cell"],
                     o["doc_id"], o["table_ord"], o["row_ord"], o["col_ord"], o["published_at"], o["method"],
                     o["provenance"]])
    con.executemany("INSERT INTO observation (obs_id, series_id, period_from, period_to, value, unit, raw_cell,"
                    " doc_id, table_ord, row_ord, col_ord, published_at, method, provenance)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING", rows)
    con.commit()
    return len(rows)


# --------------------------------------------------------------------------- batch flow
def ingest_batch(con: duckdb.DuckDBPyConnection, docs: list[dict], first_by_norm: dict[str, str],
                 ac, pattern_by_id, attrs_by_eid, imo_to_eid,
                 do_extract: bool = True, extractor: str = "llm") -> dict:
    """Run all phases for a batch of docs; returns per-doc counts."""
    counts_by_doc: dict[str, dict] = {}
    rules_gated: dict[str, list[dict]] = {}
    for d in docs:
        t0 = time.time()
        counts = {"chunks": 0, "claims": 0, "events": 0, "edges": 0, "extract_chunks": 0}
        insert_document(con, d)
        secs = section_rows_for(d)
        insert_sections(con, d["doc_id"], secs)
        chunk_rows, sent_rows, st = chunk_rows_for(con, d, secs, first_by_norm)
        tags = tag_doc_chunks(con, chunk_rows, ac, pattern_by_id, attrs_by_eid, imo_to_eid)
        insert_chunks(con, chunk_rows, sent_rows, tags)
        if do_extract and extractor in ("rules", "auto"):
            rr = rules_extract(con, d, chunk_rows, sent_rows, secs)
            rules_gated[d["doc_id"]] = rr["gated"]
            counts["observations"] = insert_observations(con, d["doc_id"], rr["observations"], d["publisher_id"])
        counts["chunks"] = int(st["chunks"])
        counts["extract_chunks"] = int(st["extract"])
        counts["wall_s"] = round(time.time() - t0, 1)
        counts_by_doc[d["doc_id"]] = counts

    if do_extract and docs and extractor in ("rules", "auto"):
        for d in docs:
            ins = insert_gated(con, rules_gated.get(d["doc_id"], []))
            counts_by_doc[d["doc_id"]].update({"claims": int(ins["claim"]), "events": int(ins["event"]),
                                               "edges": int(ins["edge"])})
    if do_extract and docs and extractor in ("llm", "auto"):
        doc_ids = [d["doc_id"] for d in docs]
        packs = pack_for_docs(con, doc_ids)
        ext = {"packs": 0, "jobs": 0, "ok": 0, "cached": 0, "errors": 0, "retries": 0,
               "cost": 0.0}
        gated_all: list[dict] = []
        if packs:
            ext = run_extraction(packs)
            gated_all = gate_packs(packs)
        # group gated rows by doc
        by_doc: dict[str, list[dict]] = defaultdict(list)
        for g in gated_all:
            by_doc[g["doc_id"]].append(g)
        for d in docs:
            g = by_doc.get(d["doc_id"], [])
            ins = insert_gated(con, g)
            for k_, v_ in (("claims", "claim"), ("events", "event"), ("edges", "edge")):
                counts_by_doc[d["doc_id"]][k_] = max(int(counts_by_doc[d["doc_id"]].get(k_) or 0), int(ins[v_]))
        return {"per_doc": counts_by_doc, "extraction": ext, "gated": len(gated_all)}
    return {"per_doc": counts_by_doc, "extraction": None, "gated": 0}


# --------------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kb.ingest_weekly")
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--since", default=None, help="only docs published >= this date (YYYY-MM-DD)")
    ap.add_argument("--limit", type=int, default=0, help="max docs (small test run)")
    ap.add_argument("--skip-extract", action="store_true", help="chunk+tag only, no LLM")
    ap.add_argument("--extractor", choices=("rules", "llm", "auto"), default="auto",
                    help="rules = deterministic kb/extract_rules (no LLM); llm = AMD LLM packs; auto = rules, then"
                         " LLM on top only if a key answers a probe. Env KB_EXTRACTOR overrides.")
    ap.add_argument("--force", action="store_true", help="re-ingest already-done docs")
    ap.add_argument("--no-pin", action="store_true", help="do not restrict AMD keys (debug only)")
    ap.add_argument("--vec-append", action="store_true", help="embed new distinct texts, append+merge vec")
    ap.add_argument("--fts", action="store_true", help="full FTS rebuild after ingest")
    ap.add_argument("--p6", action="store_true", help="P6 month rebuild for touched months")
    ap.add_argument("--repair-from", default=None,
                    help="base DB: re-ingest every doc in --db that is not in this base (implies --force);"
                         " successful extraction packs come from the ledger cache, failed ones are retried")
    ap.add_argument("--repair-journal-since", default=None,
                    help="re-ingest every doc journaled at/after this timestamp (weekly retry pass for"
                         " packs that failed with 429/503; ok packs come from the ledger cache)")
    ap.add_argument("--ledger", default=None, help="override ledger.sqlite path (tests)")
    args = ap.parse_args(argv)

    mode = resolve_extractor(args.extractor)
    if mode == "auto" and not args.skip_extract and not args.vec_append:
        mode = "auto" if llm_key_works() else "rules"
    elif mode == "llm" or (mode == "auto" and args.vec_append):
        if not args.no_pin:
            _pin_amd_keys()
        _patch_user_agent()
    print(f"extractor mode: {mode}", flush=True)
    if args.ledger:
        R.LEDGER = Path(args.ledger)

    con = duckdb.connect(args.db)
    con.execute("SET memory_limit='1GB'")
    con.execute("SET threads=2")
    con.execute(JOURNAL_DDL)
    con.commit()

    if args.vec_append:
        return vec_append(con, args)

    only_ids = None
    if args.repair_from:
        base = duckdb.connect(args.repair_from, read_only=True)
        base_ids = set(r[0] for r in base.execute("SELECT doc_id FROM document").fetchall())
        base.close()
        only_ids = set(r[0] for r in con.execute("SELECT doc_id FROM document").fetchall()) - base_ids
        args.force = True
        print(f"repair mode: {len(only_ids)} docs in {args.db} not in {args.repair_from}", flush=True)
    if args.repair_journal_since:
        only_ids = set(r[0] for r in con.execute(
            "SELECT doc_id FROM ingest_journal WHERE ingested_at >= CAST(? AS TIMESTAMP)",
            [args.repair_journal_since]).fetchall())
        args.force = True
        print(f"repair mode: {len(only_ids)} docs journaled since {args.repair_journal_since}", flush=True)
        if not only_ids:
            con.close()
            return 0
    docs = detect_new(con, since=args.since, only_ids=only_ids)
    print(f"detected {len(docs)} new in-scope docs (since={args.since})")
    if not docs:
        con.close()
        return 0

    # Pre-tag automaton once (same construction as p3_tag.main).
    pattern_by_id, pstats = P3.load_patterns(con)
    attrs_by_eid: dict = {}
    imo_to_eid: dict = {}
    for eid, attrs in con.execute(
            "SELECT entity_id, attrs FROM entity WHERE entity_id LIKE 'vessel:imo:%'").fetchall():
        a = json.loads(attrs) if attrs else {}
        attrs_by_eid[eid] = a
        imo = str(a.get("imo") or eid.rsplit(":", 1)[-1])
        imo_to_eid[imo] = eid
    ac = P3.AhoCorasick()
    for pid, p in pattern_by_id.items():
        ac.add(p["norm"], pid)
    ac.build()

    first_by_norm: dict[str, str] = {}
    for nsha, cid in con.execute(
            "SELECT norm_sha, min(chunk_id) FROM chunk GROUP BY norm_sha").fetchall():
        first_by_norm[nsha] = cid

    todo = [d for d in docs if args.force or not journal_done(con, d["doc_id"])]
    skipped = len(docs) - len(todo)
    if args.limit:
        todo = todo[:args.limit]
    print(f"todo {len(todo)} docs (skipped {skipped} already done)", flush=True)

    summary = {"docs": 0, "chunks": 0, "claims": 0, "events": 0, "edges": 0,
               "extract_chunks": 0, "by_publisher": Counter(), "errors": [],
               "extraction": None, "skipped_done": skipped, "wall_seconds": 0.0}
    t0 = time.time()

    # One extraction batch per up-to-20 docs keeps packs small enough to run at 40 rpm.
    BATCH_DOCS = 20
    for i in range(0, len(todo), BATCH_DOCS):
        chunk = todo[i:i + BATCH_DOCS]
        try:
            res = ingest_batch(con, chunk, first_by_norm, ac, pattern_by_id,
                               attrs_by_eid, imo_to_eid, do_extract=not args.skip_extract,
                               extractor=mode)
        except Exception as exc:  # noqa: BLE001 - batch-level failure; journal each doc as error
            for d in chunk:
                journal_mark(con, d["doc_id"], "error", error=f"{type(exc).__name__}: {exc}")
            summary["errors"].append({"doc_ids": [d["doc_id"] for d in chunk],
                                      "error": str(exc)})
            print(f"[BATCH ERROR] {type(exc).__name__}: {str(exc)[:200]}", flush=True)
            continue
        per_doc = res["per_doc"]
        for d in chunk:
            c = per_doc.get(d["doc_id"], {})
            journal_mark(con, d["doc_id"], "ok", counts=c)
            summary["docs"] += 1
            summary["chunks"] += int(c.get("chunks") or 0)
            summary["claims"] += int(c.get("claims") or 0)
            summary["events"] += int(c.get("events") or 0)
            summary["edges"] += int(c.get("edges") or 0)
            summary["extract_chunks"] += int(c.get("extract_chunks") or 0)
            summary["by_publisher"][d["publisher_id"]] += 1
        if res["extraction"]:
            e = res["extraction"]
            print(f"[batch {i // BATCH_DOCS + 1}] {len(chunk)} docs, {len(chunk)} chunked, "
                  f"packs={e['packs']} ok={e['ok']} cached={e['cached']} err={e['errors']} "
                  f"cost={e['cost']}", flush=True)
            if summary["extraction"] is None:
                summary["extraction"] = {"packs": 0, "jobs": 0, "ok": 0, "cached": 0,
                                         "errors": 0, "retries": 0, "cost": 0.0}
            for k in ("packs", "jobs", "ok", "cached", "errors", "retries"):
                summary["extraction"][k] += e[k]
            summary["extraction"]["cost"] = (summary["extraction"]["cost"] or 0) + (e["cost"] or 0)

    summary["wall_seconds"] = round(time.time() - t0, 1)
    summary["by_publisher"] = {k: v for k, v in sorted(summary["by_publisher"].items())}
    con.close()

    rep = {
        "phase": "W3", "db": args.db, "since": args.since, "docs_detected": len(docs),
        "docs_done": summary["docs"], "docs_skipped_done": summary["skipped_done"],
        "docs_failed": len(summary["errors"]),
        "chunks": summary["chunks"], "extract_chunks": summary["extract_chunks"],
        "claims": summary["claims"], "events": summary["events"], "edges": summary["edges"],
        "by_publisher": summary["by_publisher"], "errors": summary["errors"],
        "extraction": summary["extraction"],
        "wall_seconds": summary["wall_seconds"],
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "w3_incremental.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
    print(json.dumps(rep, indent=2))
    if rep["docs_failed"] and not rep["docs_done"]:
        # every batch failed: surface it (the cloud job used to go green with 0 docs ingested)
        print(f"ingest FAILED: {rep['docs_failed']} batch errors and no doc ingested", flush=True)
        return 1
    return 0


RETIRED_EMBED_MODELS = {"nvidia/nemotron-3-embed-1b"}  # NIM 410 Gone since 2026-11-23


def vec_append(con: duckdb.DuckDBPyConnection, args: argparse.Namespace) -> int:
    """Embed new distinct chunk texts (norm_sha not yet in vec_rows), then append+merge.

    The shared vec is a fixed-N memmap; we cannot grow it in place. Write an append shard
    (new rows only) and call p4a_embed.merge_shards to produce a merged vec/ copy, then
    relink chunk.vec_row.
    """
    import numpy as np
    import pyarrow as pa
    import pyarrow.parquet as pq
    import p4a_embed as E

    vec_dir = KB / "state" / ("_w3" if "_w3" in args.db else "vec")
    vec_rows_p = vec_dir / "vec_rows.parquet"
    if not vec_rows_p.exists():
        print(f"no existing vec at {vec_dir}; full embed path not wired here", flush=True)
        return 1
    # distinct texts whose representative chunk has no vec_row yet
    rows = con.execute("""
        SELECT norm_sha, min(chunk_id) AS chunk_id, count(*) AS n_chunks
        FROM chunk GROUP BY norm_sha HAVING min(chunk_id) NOT IN
          (SELECT chunk_id FROM read_parquet(?))
    """, [str(vec_rows_p)]).fetchall()
    print(f"new distinct texts to embed: {len(rows)}", flush=True)
    if not rows:
        return 0
    if E.MODEL in RETIRED_EMBED_MODELS:
        # NIM returns 410 Gone for this model since 2026-11-23. Its index can no longer grow;
        # new chunks stay BM25/FTS-searchable and get dense vectors when vec_v35 (W14) is extended.
        print(f"vec-append skipped: {E.MODEL} is retired (NIM 410); "
              f"{len(rows)} texts await the vec_v35 append", flush=True)
        return 0
    import tempfile
    shard = KB / "state" / "_w3" / "vec_append"
    shard.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({"chunk_id": [r[1] for r in rows]}), shard / "vec_rows.parquet")
    # embed via the same NIM path p4a_embed uses, writing to the shard dir
    tbl = con.execute(f"""
        SELECT chunk_id, context_prefix, body FROM chunk
        WHERE chunk_id IN (SELECT chunk_id FROM read_parquet('{shard.as_posix()}/vec_rows.parquet'))
    """).fetchdf()
    texts = (tbl["context_prefix"].fillna("") + " " + tbl["body"].fillna("")).str[:E.MAX_CHARS]
    ids = tbl["chunk_id"].tolist()
    batches = []
    cur, cur_tok = [], 0
    for cid, text in zip(ids, texts.tolist()):
        est = max(1, len(text or "") // 4)
        if cur and (cur_tok + est > E.MAX_TOKENS or len(cur) >= E.MAX_ITEMS):
            batches.append(cur); cur, cur_tok = [], 0
        cur.append((cid, text)); cur_tok += est
    if cur:
        batches.append(cur)
    mm_path = shard / "vec_fp16.npy"
    n_total = sum(len(b) for b in batches)
    mm = np.lib.format.open_memmap(mm_path, mode="w+", dtype=np.float16, shape=(n_total, E.DIMS))
    key = E.api_key()
    stats: dict = {}
    off = 0
    for bi, batch in enumerate(batches):
        vecs = E.embed_batch([t for _, t in batch], key, stats)
        vecs /= np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-9)
        mm[off:off + len(vecs)] = vecs.astype(np.float16)
        off += len(vecs)
        if (bi + 1) % 10 == 0:
            mm.flush()
            print(f"embedded {off}/{n_total}", flush=True)
    mm.flush()
    (shard / "meta.json").write_text(json.dumps(
        {"model": E.MODEL, "dims": E.DIMS, "rows": n_total, "dtype": "float16",
         "normalised": True, "built": time.strftime("%Y-%m-%dT%H:%M:%S")}), encoding="utf-8")
    # merge: shards_dir = parent of vec_append + existing vec dir
    shards_parent = KB / "state" / "_w3"
    merged = shards_parent / "vec_merged"
    # copy existing vec rows into a shard-style dir next to the append shard
    existing_shard = shards_parent / "vec_existing"
    existing_shard.mkdir(parents=True, exist_ok=True)
    (existing_shard / "vec_rows.parquet").write_bytes(vec_rows_p.read_bytes())
    src = np.lib.format.open_memmap(vec_dir / "vec_fp16.npy", mode="r")
    ex_mm = np.lib.format.open_memmap(existing_shard / "vec_fp16.npy", mode="w+",
                                      dtype=np.float16, shape=src.shape)
    ex_mm[:] = src[:]
    ex_mm.flush()
    (existing_shard / "meta.json").write_text(json.dumps(
        {"model": E.MODEL, "dims": E.DIMS, "rows": src.shape[0], "dtype": "float16",
         "normalised": True}), encoding="utf-8")
    E.merge_shards(shards_parent, merged)
    # relink chunk.vec_row to the merged order
    con2 = duckdb.connect(args.db)
    con2.execute("SET memory_limit='900MB'"); con2.execute("SET threads=2")
    merged_rows = pq.read_table(merged / "vec_rows.parquet").column("chunk_id").to_pylist()
    con2.execute("CREATE OR REPLACE TABLE _vec_map (chunk_id VARCHAR, row INTEGER)")
    con2.register("_vec_map_df", pa.table({"chunk_id": merged_rows,
                                           "row": list(range(len(merged_rows)))}))
    con2.execute("INSERT INTO _vec_map SELECT * FROM _vec_map_df")
    con2.execute("UPDATE chunk SET vec_row = m.row FROM _vec_map m WHERE chunk.chunk_id = m.chunk_id")
    n_null = con2.execute("SELECT count(*) FROM chunk WHERE vec_row IS NULL").fetchone()[0]
    con2.close()
    print(f"vec append+merge done: merged rows {len(merged_rows)}, unlinked {n_null}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
