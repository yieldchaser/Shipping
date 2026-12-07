"""Broker Library summary pass: LLM summaries for 2024+ broker docs + newest 8/series.

Resumable: every doc's result is cached at kb/state/_library/summaries/<doc_id>.json keyed by
content hash; a re-run skips cached docs. Budget-aware: stops when the AMD key's remaining
budget drops below $0.50 (library_llm.STOP_BUDGET_USD). Newest-first ordering, so the "now"
value lands first.

Packing: docs with <= PACK_MAX_CHARS text chars are batched 3 per call (one JSON array reply);
bigger docs are one call each. The text fed to the model is smart-truncated: section headings
plus the first ~400 chars of each section's prose, capped at MAX_CHARS (~6k tokens).

Usage:
    python -X utf8 kb/library_summarize.py --scope 2026            # 2026 docs only
    python -X utf8 kb/library_summarize.py --scope newest8          # newest 8 pre-2024 per series
    python -X utf8 kb/library_summarize.py --scope all --limit 50   # dry test of 50 docs
    python -X utf8 kb/library_summarize.py --merge-only             # merge cache into shards

The merge step attaches each cached summary to its issue in the publisher shard by doc_id.
"""
from __future__ import annotations

import argparse
import os
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.library_index import LIB_DIR, detect_series
from kb.library_llm import budget_safe, calls_made, chat, content_hash, points_spent, summarize_text
from kb.site_export import connect

CACHE = ROOT / "kb/state/_library/summaries"
CHECKPOINT = ROOT / "kb/state/_library/summarize_checkpoint.json"
SHARD: tuple[int, int] | None = None
MODEL = os.environ.get("LIB_MODEL", "DeepSeek-V4-Flash")
MAX_CHARS = 24000          # ~6k tokens
PACK_MAX_CHARS = 6000      # <= this -> 3 docs per call
PACK_PER_CALL = 3
SECTION_HEAD_CHARS = 400   # first chars of each section prose kept
PACK_CALL_CHARS = 18000    # safety cap on a packed call's input

# segments to watch in market calls (validated against canonical set)
VALID_SEGS = {"Capesize", "Panamax", "Supramax", "Handysize", "VLCC", "Suezmax",
              "Aframax", "LR2", "LR1", "MR", "LNG", "LPG", "Container", "Other"}
VALID_DIRS = {"up", "down", "flat"}


# ------------------------------------------------------------------ text build
def load_doc_text(con, doc_id: str) -> str | None:
    """Concatenate section headings + chunk bodies in order."""
    rows = con.execute("""
        SELECT s.heading_path, c.body
        FROM section s LEFT JOIN chunk c ON c.section_id = s.section_id
        WHERE s.doc_id = ? ORDER BY s.ord, c.ord
    """, [doc_id]).fetchall()
    if not rows:
        return None
    parts = []
    for hp, body in rows:
        h = " / ".join(hp) if hp else ""
        if h:
            parts.append(f"## {h}")
        if body:
            parts.append(body)
    return "\n".join(parts)


def smart_truncate(text: str, max_chars: int = MAX_CHARS) -> str:
    """Keep the lead (first 1200 chars) plus each section's first SECTION_HEAD_CHARS,
    capped at max_chars. Deterministic and heading-preserving."""
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    lead = text[:1200]
    rest = text[1200:]
    out = [lead]
    budget = max_chars - len(lead)
    # split on section headings (## lines)
    for block in rest.split("\n## "):
        block = "## " + block
        if budget <= 0:
            break
        take = block[:SECTION_HEAD_CHARS]
        out.append(take)
        budget -= len(take)
    return "\n".join(out)[:max_chars]


def _validate_summary(res: dict, doc_text: str) -> dict:
    """Drop key_numbers / market_calls whose quote is not a verbatim substring of the doc text.
    Returns the cleaned summary (numbers without a quote are dropped entirely)."""
    doc_text = doc_text or ""
    kn = []
    for n in (res.get("key_numbers") or []):
        q = (n.get("quote") or "").strip()
        if q and q in doc_text:
            kn.append({"value": n.get("value"), "quote": q})
    mc = []
    for c in (res.get("market_calls") or []):
        seg = c.get("segment")
        d = c.get("direction")
        q = (c.get("quote") or "").strip()
        if seg not in VALID_SEGS or d not in VALID_DIRS:
            continue
        if q and q in doc_text:
            mc.append({"segment": seg, "direction": d, "quote": q})
    return {
        "summary": (res.get("summary") or "").strip() or None,
        "key_numbers": kn,
        "market_calls": mc,
        "flag": res.get("flag") if isinstance(res.get("flag"), str) else None,
    }


# ------------------------------------------------------------------ scopes
def scope_docs(con, scope: str) -> list[dict]:
    """Return [{doc_id, path, publisher_id, title, published_at, series}] for the scope."""
    if scope == "newest8":
        # newest 8 per series for PRE-2024 broker docs
        rows = con.execute("""
            WITH docs AS (
                SELECT doc_id, path, publisher_id, doc_type, title, published_at
                FROM document
                WHERE doc_type IN ('broker_weekly','broker_daily','broker_monthly')
                  AND published_at < '2024-01-01'
            )
            SELECT doc_id, path, publisher_id, title, published_at FROM docs
        """).fetchall()
        out = []
        for doc_id, path, pub, title, pub_at in rows:
            out.append({"doc_id": doc_id, "path": path, "publisher_id": pub, "title": title,
                        "published_at": pub_at.isoformat() if pub_at else None,
                        "series": detect_series(path, title, pub, {})})
        # newest 8 per (publisher, series)
        by_series = defaultdict(list)
        for d in out:
            by_series[(d["publisher_id"], d["series"])].append(d)
        picked = []
        for key, ds in by_series.items():
            ds.sort(key=lambda x: x["published_at"] or "0000", reverse=True)
            picked.extend(ds[:8])
        return picked
    if scope == "2024":
        return _broker_since(con, "2024-01-01")
    if scope == "2025":
        return _broker_since(con, "2025-01-01")
    if scope == "2026":
        return _broker_since(con, "2026-01-01")
    if scope == "all":
        return _broker_since(con, "2024-01-01")
    if scope == "pre2024":   # every broker doc before 2024 (2026-12-07: owner wants full history)
        return [d for d in _broker_since(con, "1900-01-01") if (d["published_at"] or "") < "2024-01-01"]
    raise ValueError(f"unknown scope {scope}")


def _broker_since(con, d: str) -> list[dict]:
    rows = con.execute("""
        SELECT doc_id, path, publisher_id, title, published_at
        FROM document
        WHERE doc_type IN ('broker_weekly','broker_daily','broker_monthly')
          AND published_at >= ?
        ORDER BY published_at DESC
    """, [d]).fetchall()
    out = []
    for doc_id, path, pub, title, pub_at in rows:
        out.append({"doc_id": doc_id, "path": path, "publisher_id": pub, "title": title,
                    "published_at": pub_at.isoformat() if pub_at else None,
                    "series": detect_series(path, title, pub, {})})
    return out


# ------------------------------------------------------------------ cache io
def cache_path(doc_id: str) -> Path:
    return CACHE / f"{doc_id}.json"


def cache_hit(doc_id: str, text_hash: str) -> dict | None:
    p = cache_path(doc_id)
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if d.get("text_hash") != text_hash:
        return None
    return d


def save_cache(doc_id: str, text_hash: str, res: dict) -> None:
    p = cache_path(doc_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    d = {"doc_id": doc_id, "text_hash": text_hash, "summary": res,
         "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def save_checkpoint(done: list[str], last_note: str) -> None:
    CHECKPOINT.parent.mkdir(parents=True, exist_ok=True)
    with open(CHECKPOINT, "w", encoding="utf-8") as fh:
        json.dump({"done": done[-5000:], "last": last_note,
                   "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, fh)


# ------------------------------------------------------------------ packing
def _pack_call(docs: list[dict], texts: list[str]) -> str:
    """Prompt asking for a JSON array of summaries, one per doc, aligned by doc id."""
    blocks = []
    for d, t in zip(docs, texts):
        blocks.append(
            f"### DOC {d['doc_id']}\nPublisher: {d['publisher_id']}\n"
            f"Date: {d['published_at']}\nTitle: {d['title']}\nTEXT:\n{t}")
    joined = "\n\n".join(blocks)
    return f"""You are a shipping-market analyst summarizing broker reports.

Return STRICT JSON: an array with one object per DOC, in the same order, each object keyed by "doc_id":
{{
  "doc_id": "<the doc id>",
  "summary": "2-4 factual sentences",
  "key_numbers": [{{"value": "...", "quote": "verbatim fragment with the number"}}],
  "market_calls": [{{"segment": "Capesize|Panamax|Supramax|Handysize|VLCC|Suezmax|Aframax|LNG|LPG|Container|Other", "direction": "up|down|flat", "quote": "verbatim fragment"}}],
  "flag": "short notable item or null"
}}
Every quote must appear VERBATIM in its doc's text. Max 6 key_numbers and 6 market_calls per doc.
If a doc has no concrete numbers, key_numbers is [].

DOCS:
{joined}

Return only the JSON array."""
def parse_packed(text: str) -> list[dict]:
    import kb.library_llm as L
    obj = L.parse_json(text)
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict) and "summaries" in obj:
        return obj["summaries"]
    return []


# ------------------------------------------------------------------ main
def run(scope: str, limit: int | None, dry_run: bool) -> int:
    """Streaming, memory-light summary pass. Holds at most one batch of doc texts in RAM.

    Order is newest-first (scope_docs sorts by published_at DESC). Each doc's text is
    read, hashed, truncated and cached to disk before the next batch is read; the
    checkpoint is written every 20 batches so a crash resumes from the cache."""
    con = connect()
    # 6 shards run side by side against the 5 GB KB; keep each one's buffer pool small.
    con.execute(f"SET memory_limit='{os.environ.get('LIB_DUCK_MEM', '256MB')}'")
    con.execute("SET threads=1")
    try:
        docs = scope_docs(con, scope)
        print(f"scope={scope}: {len(docs)} docs")
        if limit:
            docs = docs[:limit]

        n_done = 0
        todo_docs = []   # metadata only, no text held
        for d in docs:
            d["text"] = None
            d["text_hash"] = None
            d["trunc"] = None
            cp = cache_path(d["doc_id"])
            if cp.exists():
                n_done += 1
                continue
            todo_docs.append(d)
        if SHARD:
            si, sn = SHARD
            todo_docs = [d for d in todo_docs if int(content_hash(d["doc_id"])[:8], 16) % sn == si]
            print(f"shard {si}/{sn}")
        print(f"cached already: {n_done}, new to do: {len(todo_docs)}")
        if os.environ.get("LIB_REVERSE"):   # oldest-first lane meets newest-first lanes in the middle
            todo_docs.reverse()
        if dry_run or not todo_docs:
            print("dry-run (or nothing to do); exiting")
            return 0

        # build batch list (metadata only): pack small docs 3-per-call, big single.
        # We decide packable vs single after reading text; instead stream: read a
        # window of up to 12 docs, bucket them, and process — bounded RAM.
        WINDOW = int(os.environ.get("LIB_WINDOW", "12"))
        total = len(todo_docs)
        idx = 0
        batches_done = 0
        while idx < total:
            if not budget_safe():
                print(f"budget exhausted at doc {idx}/{total}; stopping")
                break
            # skip docs another lane (or a manual pass) cached since this run started
            window = [d for d in todo_docs[idx:idx + WINDOW] if not cache_path(d["doc_id"]).exists()]
            if not window:
                idx += WINDOW
                continue
            # load + truncate the window
            for d in window:
                text = load_doc_text(con, d["doc_id"])
                if text is None:
                    d["text"] = ""
                    d["text_hash"] = content_hash("")
                    d["trunc"] = ""
                    continue
                d["text"] = text
                d["text_hash"] = content_hash(text)
                d["trunc"] = smart_truncate(text)
            # bucket into calls
            small = [d for d in window if len(d["trunc"]) <= PACK_MAX_CHARS]
            big = [d for d in window if len(d["trunc"]) > PACK_MAX_CHARS]
            batches = []
            for i in range(0, len(small), PACK_PER_CALL):
                batches.append(small[i:i + PACK_PER_CALL])
            for d in big:
                batches.append([d])

            def _call(batch):
                texts = [d["trunc"] for d in batch]
                if len(batch) == 1:
                    res = summarize_text(MODEL, texts[0], batch[0]["title"],
                                         batch[0]["publisher_id"], batch[0]["published_at"])
                    return [{"doc_id": batch[0]["doc_id"], **res}]
                data = chat(MODEL, [{"role": "user", "content": _pack_call(batch, texts)}],
                            max_tokens=4000)
                return parse_packed(data["choices"][0]["message"]["content"])

            # LLM calls for the window run concurrently (LIB_CONC per process, default 4);
            # DB reads and cache writes stay on this thread.
            import concurrent.futures as _cf
            if not budget_safe():
                print("budget exhausted mid-window; stopping")
                break
            t0 = time.time()
            with _cf.ThreadPoolExecutor(max_workers=int(os.environ.get("LIB_CONC", "4"))) as _ex:
                _futs = [(_ex.submit(_call, b), b) for b in batches]
            results = []
            for _f, b in _futs:
                try:
                    results.append((b, _f.result()))
                except Exception as e:  # noqa: BLE001
                    print(f"batch: {e}")
            for batch, per_doc in results:
                ok = 0
                for r in per_doc:
                    did = r.get("doc_id")
                    match = next((d for d in batch if d["doc_id"] == did), None)
                    if match is None:
                        continue
                    cleaned = _validate_summary(r, match["text"])
                    save_cache(did, match["text_hash"], cleaned)
                    ok += 1
                    n_done += 1
                batches_done += 1
                print(f"window@doc{idx} batch: saved {ok}, calls={calls_made()}, "
                      f"points=${points_spent():.4f}, {n_done}/{total} docs, "
                      f"{(time.time()-t0):.0f}s")
                if batches_done % 20 == 0:
                    save_checkpoint([d["doc_id"] for d in todo_docs[:idx]],
                                    f"scope={scope} batches={batches_done} saved={n_done}")

            idx += WINDOW
            # free the window texts
            for d in window:
                d["text"] = None
                d["trunc"] = None

        save_checkpoint([d["doc_id"] for d in todo_docs], "finished")
        print(f"\nDONE: {n_done} docs summarized, calls={calls_made()}, "
              f"points=${points_spent():.6f}, budget_left=${lib_budget()}")
        return 0
    finally:
        con.close()


def lib_budget() -> str:
    import kb.library_llm as L
    b = L.remaining_budget()
    return f"{b:.3f}" if b is not None else "unknown"


# ------------------------------------------------------------------ merge
def merge_into_shards() -> int:
    """Attach cached summaries to the matching issue in each publisher shard by doc_id."""
    from kb.library_index import build_index
    merged = 0
    for shard in LIB_DIR.glob("*.json"):
        if shard.name in ("index.json",):
            continue
        obj = json.loads(shard.read_text(encoding="utf-8"))
        for it in obj.get("issues", []):
            cp = cache_path(it["doc_id"])
            if cp.exists():
                d = json.loads(cp.read_text(encoding="utf-8"))
                it["summary"] = d.get("summary")
                merged += 1
        shard.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")),
                         encoding="utf-8")
    print(f"merged summaries into shards: {merged}")
    return merged


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scope", default="2026", choices=["all", "2024", "2025", "2026", "newest8", "pre2024"])
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--merge-only", action="store_true")
    ap.add_argument("--shard", default=None, help="i/N: process only shard i of N (parallel runs)")
    args = ap.parse_args(argv)
    if args.shard:
        global SHARD, CHECKPOINT
        i, n = (int(x) for x in args.shard.split("/"))
        SHARD = (i, n)
        CHECKPOINT = CHECKPOINT.with_name(f"summarize_checkpoint_s{i}of{n}.json")
    if args.merge_only:
        return merge_into_shards()
    return run(args.scope, args.limit, args.dry_run)


if __name__ == "__main__":
    main()
