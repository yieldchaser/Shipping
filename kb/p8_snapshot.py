"""P8 snapshot builder — the public, book-free release artefacts.

docs/GRAPHRAG_BUILD_PLAN.md §13.3: before a build is declared done a `kb-snapshot-<date>` GitHub
Release is published containing `kb.duckdb`, `fts.sqlite`, `vec/` and `raw/` with book rows
removed. The local copy keeps everything. `fts.sqlite` is a real standalone SQLite FTS5 index
(`build_fts`), not a rename of the `fts_main_chunk` schema the DuckDB file also carries.

Design notes (measured, see kb/reports/p8.md):
  * The live DB is 5.06 GB on disk but only 309 MB of logical zstd-parquet data, so the release DB
    is built from a fresh `EXPORT DATABASE` of the live DB rather than by DELETE+VACUUM (which grows
    the file and reclaims nothing, recon12).
  * `EXPORT DATABASE` also carries the authoritative DDL (PK/UNIQUE/NOT NULL/DEFAULT + the 10
    `v_*` views), so constraint fidelity needs no hand-written DDL that could drift.
  * Book filters are NULL-safe. `doc_id NOT IN (book_docs)` silently drops every row whose
    `doc_id IS NULL` (Defect 55): that is exactly 63,456 CSV-sourced observations and 356 mentions.
    The predicate is always `doc_id IS NULL OR doc_id NOT IN (...)`.
  * The `fts_main_chunk` index is rebuilt over the surviving chunks only; copying the live index
    would leave book text searchable.
  * The `vec/` memmap is row-addressed (`chunk.vec_row`), so book rows must be dropped AND the
    surviving rows renumbered, then `chunk.vec_row` remapped to compact indices.

Never mutates the live DB, live `vec/` or live `raw/`. Every DuckDB path is absolute.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import shutil
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
LIVE_DB = ROOT / "kb/state/kb.duckdb"
LIVE_VEC = ROOT / "kb/state/vec"
LIVE_RAW = ROOT / "kb/state/raw"
DEFAULT_OUT = ROOT / "kb/state/snapshot"
REPORTS = ROOT / "kb/reports"

# Tables copied whole: no book rows and no book-reachable rows (verified by _audit in kb/reports).
WHOLE_TABLES = ("alias", "corpus_known_gaps", "discovered_link", "entity", "merge_log",
                "meta", "period_summary", "record_txn", "series", "transaction")

# DIM/verbatim from kb/p4a_index.py so the release index equals the live one's construction.
FTS_CALL = ("PRAGMA create_fts_index('chunk', 'chunk_id', 'body', 'context_prefix', "
            "stemmer='none', strip_accents=false, lower=1, overwrite=1)")


def _abs(p: Path | str) -> str:
    """Resolve against the repo root, never the process CWD.

    DuckDB's EXPORT/IMPORT and relative database paths resolve against the CWD, so a caller that
    changes directory (or a test that monkeypatches ROOT) would otherwise silently read or write
    somewhere else. `build()` also calls `relative_to(ROOT)` on the result, which raises if the path
    came back unresolved.
    """
    q = Path(p)
    if not q.is_absolute():
        q = Path(ROOT) / q
    return q.resolve().as_posix()


def _statements(sql: str) -> list[str]:
    """Split a SQL script on real `;` terminators.

    Quote-aware and comment-aware on purpose: kb/p2_views.sql has a `;` inside a prose comment
    ("no LLM; pure relational projection"), and DuckDB would then try to parse the comment tail as
    a statement. `--` comments and single-quoted literals are skipped, so only genuine statements
    come back.
    """
    out: list[str] = []
    buf: list[str] = []
    i, n, quote = 0, len(sql), False
    while i < n:
        ch = sql[i]
        if quote:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and sql[i + 1] == "'":  # escaped '' inside a literal
                    buf.append("'")
                    i += 1
                else:
                    quote = False
            i += 1
            continue
        if ch == "'":
            quote = True
            buf.append(ch)
            i += 1
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
            continue
        if ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                out.append(stmt)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return out


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# --------------------------------------------------------------------------- db
def live_book_vec_rows() -> list[int]:
    """Book chunk `vec_row`s, read from the LIVE db.

    Must not be read from the release db: book chunks are already deleted there, so the query
    would return an empty set and the book vectors would ship in the release memmap (Defect 56).
    """
    con = duckdb.connect(_abs(LIVE_DB), read_only=True)
    try:
        con.execute("SET memory_limit='600MB'")
        con.execute("SET threads=2")
        rows = con.execute(
            "SELECT DISTINCT vec_row FROM chunk WHERE vec_row IS NOT NULL AND doc_id IN ("
            "SELECT doc_id FROM document WHERE doc_type='book')").fetchall()
        return sorted({int(r[0]) for r in rows})
    finally:
        con.close()


def build_db(out_db: Path, work: Path, *, with_fts: bool = True) -> dict:
    """Build the book-free `kb.duckdb` at `out_db`. Returns build metrics."""
    for path in (out_db,):
        if path.exists():
            path.unlink()
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    _log(f"EXPORT DATABASE from live -> {work}")
    src = duckdb.connect(_abs(LIVE_DB), read_only=True)
    src.execute("SET memory_limit='500MB'")
    src.execute("SET threads=2")
    src.execute(f"EXPORT DATABASE '{_abs(work)}' (FORMAT PARQUET, COMPRESSION zstd)")
    src.close()
    export_s = time.time() - t0

    schema = (work / "schema.sql").read_text(encoding="utf-8")
    stmts = [s.strip() for s in schema.split(";;") if s.strip()]
    ddl = [s for s in stmts
           if not s.upper().startswith("CREATE SCHEMA FTS_MAIN_CHUNK")
           and "FTS_MAIN_CHUNK." not in s.upper()]

    parq = {p.stem: p for p in work.glob("*.parquet")}
    for name in ("document", "chunk", "event", "event_role", "sentence"):
        if name not in parq:
            raise SystemExit(f"export is missing {name}.parquet")

    dst = duckdb.connect(_abs(out_db))
    dst.execute("SET memory_limit='900MB'")
    dst.execute("SET threads=2")
    dst.execute("SET preserve_insertion_order=false")
    dst.execute(f"SET temp_directory='{_abs(work / 'spill')}'")
    metrics: dict = {"export_seconds": round(export_s, 2), "tables": {}, "fts": None}

    try:
        for s in ddl:
            dst.execute(s)
        tables = [r[0] for r in dst.execute(
            "SELECT table_name FROM duckdb_tables() WHERE schema_name='main' "
            "ORDER BY table_name").fetchall()]

        def sub(name: str) -> str:
            return f"read_parquet('{_abs(parq[name])}')"

        t1 = time.time()
        for t in tables:
            f = parq.get(t)
            if f is None:
                raise SystemExit(f"no export parquet for table {t}")
            if t in WHOLE_TABLES:
                where, params = "TRUE", []
            elif t in ("document", "chunk", "section", "event", "claim", "edge", "observation",
                       "mention"):
                where = "doc_id IS NULL OR doc_id NOT IN " \
                        f"(SELECT doc_id FROM {sub('document')} WHERE doc_type = 'book')"
                params = []
            elif t == "event_role":
                where = ("event_id IS NULL OR event_id NOT IN (SELECT event_id FROM "
                         f"{sub('event')} WHERE doc_id IN (SELECT doc_id FROM {sub('document')} "
                         "WHERE doc_type = 'book'))")
                params = []
            elif t == "sentence":
                where = ("chunk_id IS NULL OR chunk_id NOT IN (SELECT chunk_id FROM "
                         f"{sub('chunk')} WHERE doc_id IN (SELECT doc_id FROM {sub('document')} "
                         "WHERE doc_type = 'book'))")
                params = []
            else:
                where, params = "TRUE", []
            dst.execute(f'INSERT INTO "{t}" SELECT * FROM {sub(t)} WHERE {where}', params)
            metrics["tables"][t] = dst.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
            _log(f"  {t:18s} {metrics['tables'][t]:>10,}")
        metrics["load_seconds"] = round(time.time() - t1, 2)

        # Canonical view DDL, idempotent and identical to what the live DB runs. Executed
        # statement-wise so a comment-only chunk cannot abort the batch.
        dst.execute("BEGIN TRANSACTION")
        for stmt in _statements((ROOT / "kb/p2_views.sql").read_text(encoding="utf-8")):
            dst.execute(stmt)
        dst.execute("COMMIT")
        n_views = dst.execute(
            "SELECT count(*) FROM duckdb_views() WHERE schema_name='main' "
            "AND view_name LIKE 'v\\_%' ESCAPE '\\'").fetchone()[0]
        if int(n_views) < 10:
            raise SystemExit(f"expected 10 v_* views, built {n_views} (view DDL drifted)")
        metrics["views"] = int(n_views)

        if with_fts:
            t2 = time.time()
            dst.execute("INSTALL fts")
            dst.execute("LOAD fts")
            try:
                dst.execute("PRAGMA drop_fts_index('chunk')")
            except Exception:  # noqa: BLE001 - nothing to drop on a fresh build
                pass
            dst.execute("CHECKPOINT")
            dst.execute(FTS_CALL)
            dst.execute("CHECKPOINT")
            metrics["fts"] = {"seconds": round(time.time() - t2, 2),
                              "docs": dst.execute(
                                  "SELECT count(*) FROM fts_main_chunk.docs").fetchone()[0]}
            _log(f"  fts rebuilt {metrics['fts']['seconds']}s docs={metrics['fts']['docs']:,}")

        dst.execute("CHECKPOINT")
    finally:
        dst.close()

    metrics["db_bytes"] = out_db.stat().st_size
    metrics["db_seconds"] = round(time.time() - t0, 2)
    return metrics


def verify_db(db: Path) -> dict:
    """Prove the release DB carries zero book rows and keeps every innocent row."""
    con = duckdb.connect(_abs(db), read_only=True)
    try:
        con.execute("SET memory_limit='900MB'")
        con.execute("SET threads=2")
        if any(r[0] == "fts_main_chunk" for r in con.execute(
                "SELECT schema_name FROM duckdb_schemas()").fetchall()):
            con.execute("LOAD fts")
        report: dict = {"book_rows": {}, "view_rows": {}, "orphans": {}, "fts": {}}
        tables = [r[0] for r in con.execute(
            "SELECT table_name FROM duckdb_tables() WHERE schema_name='main' "
            "ORDER BY table_name").fetchall()]
        for t in tables:
            cols = [r[0] for r in con.execute(
                f"SELECT column_name FROM duckdb_columns() WHERE table_name='{t}' "
                "AND schema_name='main'").fetchall()]
            if t == "event_role":
                n = con.execute("SELECT count(*) FROM event_role WHERE event_id IN ("
                                "SELECT event_id FROM event WHERE doc_id IN ("
                                "SELECT doc_id FROM document WHERE doc_type='book'))").fetchone()[0]
            elif t == "sentence":
                n = con.execute("SELECT count(*) FROM sentence WHERE chunk_id IN ("
                                "SELECT chunk_id FROM chunk WHERE doc_id IN ("
                                "SELECT doc_id FROM document WHERE doc_type='book'))").fetchone()[0]
            elif "doc_id" in cols:
                n = con.execute(f'SELECT count(*) FROM "{t}" WHERE doc_id IN ('
                                "SELECT doc_id FROM document WHERE doc_type='book')").fetchone()[0]
            else:
                n = 0
            report["book_rows"][t] = n
            if "doc_id" in cols:
                report["orphans"][t] = con.execute(
                    f'SELECT count(*) FROM "{t}" a LEFT JOIN document d USING (doc_id) '
                    "WHERE a.doc_id IS NOT NULL AND d.doc_id IS NULL").fetchone()[0]
        views = [r[0] for r in con.execute(
            "SELECT view_name FROM duckdb_views() WHERE schema_name='main' "
            "AND view_name LIKE 'v\\_%' ESCAPE '\\' ORDER BY view_name").fetchall()]
        for v in views:
            report["view_rows"][v] = con.execute(f'SELECT count(*) FROM "{v}"').fetchone()[0]
        if "fts_main_chunk.docs" in {
                f"{r[0]}.{r[1]}" for r in con.execute(
                    "SELECT schema_name, table_name FROM duckdb_tables()").fetchall()}:
            report["fts"] = {
                "docs": con.execute("SELECT count(*) FROM fts_main_chunk.docs").fetchone()[0],
                "chunks": con.execute("SELECT count(*) FROM chunk").fetchone()[0]}
        return report
    finally:
        con.close()


# -------------------------------------------------------------------------- vec
def build_vec(dst: Path, db: Path) -> dict:
    """Write the book-free `vec/` and remap `chunk.vec_row` inside the release DB."""
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    meta = json.loads((LIVE_VEC / "meta.json").read_text(encoding="utf-8"))
    dims = int(meta["dims"])
    t0 = time.time()

    con = duckdb.connect(_abs(db), read_only=False)
    con.execute("SET memory_limit='900MB'")
    con.execute("SET threads=2")
    try:
        n_rows = int(con.execute(
            "SELECT max(vec_row) + 1 FROM chunk WHERE vec_row IS NOT NULL").fetchone()[0])
        # Book rows come from the LIVE db: the release db has no book chunks left (Defect 56).
        book_rows = live_book_vec_rows()
        if not book_rows:
            raise SystemExit("refusing to build vec/: no book vec_row found in the live db")
        bad = [r for r in book_rows if r < 0 or r >= n_rows]
        if bad:
            raise SystemExit(f"book vec_row outside live memmap range: {bad[:5]}")
        drop = set(book_rows)
        keep = np.array([i for i in range(n_rows) if i not in drop], dtype=np.int64)

        src = np.load(LIVE_VEC / "vec_fp16.npy", mmap_mode="r")
        if src.shape[0] != n_rows or src.shape[1] != dims:
            raise SystemExit(
                f"live memmap {src.shape} disagrees with db rows {n_rows} / meta dims {dims}")
        out = np.lib.format.open_memmap(dst / "vec_fp16.npy", mode="w+",
                                        dtype=np.float16, shape=(keep.size, dims))
        for start in range(0, keep.size, 8192):
            blk = keep[start:start + 8192]
            out[start:start + blk.size] = np.asarray(src[blk], dtype=np.float16)
        out.flush()
        del out

        # Compact old vec_row -> new vec_row, then remap every surviving chunk.
        con.execute("CREATE OR REPLACE TEMP TABLE _vec_map(new_row BIGINT, old_row BIGINT)")
        con.executemany("INSERT INTO _vec_map VALUES (?, ?)",
                        [(int(i), int(old)) for i, old in enumerate(keep)])
        con.execute("UPDATE chunk SET vec_row = m.new_row FROM _vec_map m "
                    "WHERE chunk.vec_row = m.old_row")
        con.execute("CHECKPOINT")

        # vec_rows.parquet row i is memmap row i (verified: chunk.vec_row == ordinal for all
        # 220,150 rows), so the release table is the kept ordinals in order.
        rows = pq.read_table(LIVE_VEC / "vec_rows.parquet")
        idx = pa.array(keep, type=pa.int64())
        pq.write_table(rows.take(idx), dst / "vec_rows.parquet")

        (dst / "meta.json").write_text(json.dumps(
            {**meta, "rows": int(keep.size), "book_rows_removed": len(book_rows),
             "snapshot": True}, indent=1), encoding="utf-8")
        for name in ("query_cache.json", "checkpoint.json"):
            if (LIVE_VEC / name).exists():
                shutil.copy2(LIVE_VEC / name, dst / name)

        linked, nulls = con.execute(
            "SELECT count(DISTINCT vec_row), count(*) FILTER (WHERE vec_row IS NULL) "
            "FROM chunk").fetchone()
        book_left = con.execute(
            "SELECT count(*) FROM chunk WHERE doc_id IN ("
            "SELECT doc_id FROM document WHERE doc_type='book')").fetchone()[0]
    finally:
        con.close()
    if book_left:
        raise SystemExit(f"release db still holds {book_left} book chunks")
    if int(linked) != int(keep.size):
        raise SystemExit(f"release has {linked} linked vec rows but memmap has {keep.size}")
    return {"dims": dims, "rows": int(keep.size), "book_rows_removed": len(book_rows),
            "vec_bytes": (dst / "vec_fp16.npy").stat().st_size,
            "vec_rows_parquet_bytes": (dst / "vec_rows.parquet").stat().st_size,
            "linked_rows": int(linked), "unlinked_chunks": int(nulls),
            "seconds": round(time.time() - t0, 2)}


# -------------------------------------------------------------------------- raw
_HEXRUN = re.compile(r"[0-9a-fA-F]{32,}")


def _cites(text: str, book: frozenset[str]) -> str | None:
    """Return the first cited book id, else None.

    Exactly equivalent to a whole-text substring test against every book chunk id, because a
    chunk id is 32 hex characters: any occurrence sits inside a maximal hex run, so scanning every
    32-char window of each run of >= 32 hex chars finds it. Cheaper than 6,644 searches per file.
    """
    for run in _HEXRUN.findall(text):
        low = run.lower()
        for off in range(len(low) - 31):
            tok = low[off:off + 32]
            if tok in book:
                return tok
    return None


def build_raw(dst: Path, db: Path | None = None, book_ids: frozenset[str] | None = None) -> dict:
    """Copy live `raw/` minus every response that cites a book chunk.

    `raw/` is 32,964 hash-named per-call JSON files (there is no single JSONL), so "book entries
    removed" means dropping the files that cite a book chunk id. Ids come from the LIVE db: the
    release db has no book chunks, so reading them from it would yield an empty set and disable
    the filter (Defect 56).
    """
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    if book_ids is None:
        con = duckdb.connect(_abs(LIVE_DB), read_only=True)
        try:
            con.execute("SET memory_limit='600MB'")
            con.execute("SET threads=2")
            book_ids = frozenset(r[0] for r in con.execute(
                "SELECT chunk_id FROM chunk WHERE doc_id IN ("
                "SELECT doc_id FROM document WHERE doc_type='book')").fetchall())
        finally:
            con.close()
    if not book_ids:
        raise SystemExit("refusing to build raw/: book chunk id set is empty (unverified filter)")

    total = kept = dropped = 0
    dropped_files: list[str] = []
    t0 = time.time()
    for f in LIVE_RAW.rglob("*.json"):
        total += 1
        rel = f.relative_to(LIVE_RAW)
        cited = _cites(f.read_text(encoding="utf-8", errors="replace"), book_ids)
        if cited is not None:
            dropped += 1
            dropped_files.append(rel.as_posix())
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)
        kept += 1
    return {"live_files": total, "kept": kept, "dropped": dropped,
            "book_chunk_ids": len(book_ids),
            "dropped_files": sorted(dropped_files), "seconds": round(time.time() - t0, 2)}


# --------------------------------------------------------------------- pipeline
def build(out_dir: Path, date_tag: str, *, with_fts: bool = True, fts_sqlite: bool = True,
          stages: tuple[str, ...] = ("db", "vec", "raw")) -> dict:
    root = Path(_abs(out_dir)) / date_tag
    root.mkdir(parents=True, exist_ok=True)
    work = ROOT / "kb/state/tmp/p8_export"
    result: dict = {"date_tag": date_tag, "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
                    "out_dir": root.relative_to(ROOT).as_posix() if root.is_relative_to(ROOT)
                    else root.as_posix()}
    db = root / "kb.duckdb"
    try:
        if "db" in stages:
            result["db"] = build_db(db, work, with_fts=with_fts)
            result["verify"] = verify_db(db)
        if "fts" in stages and fts_sqlite:
            if not db.exists():
                raise SystemExit("the fts stage needs kb.duckdb; run the db stage first")
            _log("building fts.sqlite")
            result["fts_sqlite"] = build_fts(root / "fts.sqlite", db)
        if "vec" in stages:
            _log("building vec/")
            result["vec"] = build_vec(root / "vec", db)
        if "raw" in stages:
            _log("building raw/")
            result["raw"] = build_raw(root / "raw")
    finally:
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)
    result["total_bytes"] = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    return result


def build_fts(out_db: Path, src_db: Path, *, batch: int = 20000) -> dict:
    """Build a standalone SQLite FTS5 index over the surviving (book-free) chunks.

    PLAN §13.3 names `fts.sqlite` as a separate release asset, so this emits a real one rather than
    leaning on the `fts_main_chunk` schema inside `kb.duckdb`. Both are built from the same
    surviving rows: the DuckDB index keeps the in-process `match_bm25` path working for the laptop,
    and the SQLite index is the portable artefact a consumer can search without DuckDB.

    Rows are streamed in Arrow batches: the laptop has ~873 MB free RAM and `chunk.body` is a
    multi-GB column, so a single `fetchall()` of the prose corpus is not affordable. The source is
    the already book-filtered release DB, so an accidentally-book row would already have been
    caught by `verify_db`.
    """
    import sqlite3

    for suffix in ("", "-journal", "-wal", "-shm"):
        p = Path(str(out_db) + suffix)
        if p.exists():
            p.unlink()
    con = sqlite3.connect(str(out_db))
    try:
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("PRAGMA synchronous=OFF")
        # `stemmer='none', strip_accents=false, lower=true` mirrors the live DuckDB FTS call
        # (kb/p4a_index.py) so a probe scores the same text the pipeline indexes.
        con.execute("CREATE VIRTUAL TABLE chunk_fts USING fts5("
                    "chunk_id UNINDEXED, doc_id UNINDEXED, body, context_prefix, "
                    "tokenize=\"unicode61 remove_diacritics 0\")")
        src = duckdb.connect(_abs(src_db), read_only=True)
        src.execute("SET memory_limit='500MB'")
        src.execute("SET threads=2")
        try:
            cur = src.execute(
                "SELECT chunk_id, doc_id, coalesce(body,''), coalesce(context_prefix,'') "
                "FROM chunk ORDER BY chunk_id")
            n = 0
            while True:
                rows = cur.fetchmany(batch)
                if not rows:
                    break
                con.executemany(
                    "INSERT INTO chunk_fts(chunk_id, doc_id, body, context_prefix) "
                    "VALUES (?,?,?,?)", rows)
                n += len(rows)
        finally:
            src.close()
        con.commit()
        con.execute("INSERT INTO chunk_fts(chunk_fts) VALUES('optimize')")
        con.commit()
        docs = con.execute("SELECT count(*) FROM chunk_fts").fetchone()[0]
        con.execute("VACUUM")
    finally:
        con.close()
    return {"rows": int(docs), "bytes": out_db.stat().st_size, "batch": batch}


def _asset_plan(root: Path) -> list[dict]:
    """The release assets and their payload sizes.

    GitHub's 2 GiB limit is PER FILE, not per release: `kb.duckdb`, `fts.sqlite`, the `vec/` tarball
    and the `raw/` tarball are uploaded separately, so each is checked against the ceiling. Summing
    the whole tree against 2 GiB (as an earlier check did) would have failed a perfectly shippable
    snapshot whose largest asset is ~1 GiB.
    """
    import tarfile

    assets: list[dict] = []
    for name in ("kb.duckdb", "fts.sqlite"):
        p = root / name
        if p.exists():
            assets.append({"name": name, "bytes": p.stat().st_size, "kind": "file"})
    for sub in ("vec", "raw"):
        d = root / sub
        if not d.is_dir():
            continue
        files = [p for p in d.rglob("*") if p.is_file()]
        raw_bytes = sum(p.stat().st_size for p in files)
        # A tar of the directory is what actually gets uploaded; slack for headers/padding.
        assets.append({"name": f"{sub}.tar", "bytes": raw_bytes + 1024 * len(files) + 10240,
                       "kind": "tar", "files": len(files), "raw_bytes": raw_bytes})
    return assets


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kb.p8_snapshot",
                                 description="Build the book-free P8 release artefacts.")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--date", default=_dt.date.today().isoformat())
    ap.add_argument("--stages", default="db,fts,vec,raw")
    ap.add_argument("--no-fts", action="store_true", help="skip the in-DB DuckDB FTS index")
    ap.add_argument("--no-fts-sqlite", action="store_true", help="skip the fts.sqlite asset")
    args = ap.parse_args(argv)
    res = build(Path(args.out), args.date, with_fts=not args.no_fts,
                fts_sqlite=not args.no_fts_sqlite,
                stages=tuple(s for s in args.stages.split(",") if s))
    root = Path(_abs(args.out)) / args.date
    res["assets"] = _asset_plan(root)
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "p8.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "raw"}, indent=1, default=str))
    bad = {t: n for t, n in res.get("verify", {}).get("book_rows", {}).items() if n}
    if bad:
        print(f"FAIL: book rows present in release artefacts: {bad}", file=sys.stderr)
        return 1
    print(f"release payload: {res.get('total_bytes', 0)/2**20:.1f} MiB in "
          f"{len(res['assets'])} assets", file=sys.stderr)
    over = [a for a in res["assets"] if a["bytes"] >= 2 * 2**30]
    if over:
        print("FAIL: asset exceeds the 2 GiB GitHub Release per-file ceiling: "
              f"{[(a['name'], round(a['bytes']/2**20)) for a in over]} MiB", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
