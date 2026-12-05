"""Append embeddings for chunks added after the vec_v35 build, then link chunk.vec_row.

vec_v35 (nemotron-3.5-embed-1b, W14) mirrors the old `vec/` row order for its first `base_rows`
rows, so existing chunk.vec_row values stay valid. New distinct texts (chunks whose norm_sha has
no vector yet) are embedded with the same model / input_type / truncation and appended; every
chunk sharing an embedded norm_sha is linked to that row. Needs the KB write lock (run when no
other process has kb.duckdb open). Idempotent: re-running embeds only what is still unlinked.

    python -X utf8 -m kb.vec_v35_append [--dry-run] [--limit N]
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kb"))
import p4a_embed_v35 as E  # noqa: E402

DB = ROOT / "kb/state/kb.duckdb"
V35 = ROOT / "kb/state/vec_v35"
BLOCK = 64


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    meta = json.loads((V35 / "meta.json").read_text(encoding="utf-8"))
    if not meta.get("complete"):
        print("vec_v35 is not complete; run p4a_embed_v35 first", flush=True)
        return 1
    ids = pq.read_table(V35 / "vec_rows.parquet").column("chunk_id").to_pylist() \
        if (V35 / "vec_rows.parquet").exists() else \
        pq.read_table(ROOT / "kb/state/vec/vec_rows.parquet").column("chunk_id").to_pylist()
    mm_old = np.load(V35 / "vec_fp16.npy", mmap_mode="r")
    n_old = mm_old.shape[0]
    if len(ids) != n_old:
        print(f"row list {len(ids)} != matrix rows {n_old}; refusing", flush=True)
        return 1
    con = duckdb.connect(a.db, read_only=a.dry_run)
    con.execute("SET memory_limit='600MB'")
    con.execute("SET threads=2")
    con.register("_v35_ids", pa.table({"chunk_id": ids, "row": list(range(n_old))}))
    # distinct texts with no vector: no chunk sharing the norm_sha has a row in the index
    todo = con.execute("""
        SELECT c.norm_sha, min(c.chunk_id) AS cid
        FROM chunk c JOIN document d USING (doc_id)
        WHERE d.doc_type <> 'book'
          AND c.norm_sha NOT IN (SELECT c2.norm_sha FROM chunk c2 JOIN _v35_ids v ON v.chunk_id = c2.chunk_id)
        GROUP BY c.norm_sha ORDER BY cid""").fetchall()
    if a.limit:
        todo = todo[:a.limit]
    print(f"index rows {n_old}; new distinct texts to embed: {len(todo)}", flush=True)
    if a.dry_run or not todo:
        unlinked = con.execute("SELECT count(*) FROM chunk WHERE vec_row IS NULL").fetchone()[0]
        print(f"chunks with vec_row NULL: {unlinked}", flush=True)
        if not todo and not a.dry_run:
            _link(con, ids)
        con.close()
        return 0
    cids = [t[1] for t in todo]
    key = E.api_key()
    state = {"lock": threading.Lock(), "requests": 0, "tokens": 0, "errors": 0}
    new = np.zeros((len(cids), E.DIMS), dtype=np.float16)
    skipped: list[int] = []
    for s in range(0, len(cids), BLOCK):
        block = cids[s:s + BLOCK]
        texts = E.fetch_texts_block(con, block)
        vecs, bad = E.embed_block(texts, key, state)
        vecs /= np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-9)
        new[s:s + len(block)] = vecs.astype(np.float16)
        skipped += [n_old + s + i for i in bad]
        print(f"embedded {min(s + BLOCK, len(cids))}/{len(cids)} (errors {state['errors']})", flush=True)
    total = n_old + len(cids)
    tmp = V35 / "vec_fp16.next.npy"
    mm = np.lib.format.open_memmap(tmp, mode="w+", dtype=np.float16, shape=(total, E.DIMS))
    for s in range(0, n_old, 20_000):
        e = min(s + 20_000, n_old)  # never spill the copy into the appended rows
        mm[s:e] = mm_old[s:e]
    mm[n_old:] = new
    mm.flush()
    del mm, mm_old
    all_ids = ids + cids
    pq.write_table(pa.table({"chunk_id": all_ids}), V35 / "vec_rows.next.parquet")
    (V35 / "vec_fp16.next.npy").replace(V35 / "vec_fp16.npy")
    (V35 / "vec_rows.next.parquet").replace(V35 / "vec_rows.parquet")
    meta.update({"rows": total, "base_rows": meta.get("base_rows", n_old),
                 "appended_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 "skipped_rows": sorted(set(meta.get("skipped_rows") or []) | set(skipped))})
    (V35 / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    con.unregister("_v35_ids")
    _link(con, all_ids)
    con.close()
    print(f"appended {len(cids)} rows -> {total}; requests {state['requests']}, skipped {len(skipped)}", flush=True)
    return 0


def _link(con: duckdb.DuckDBPyConnection, ids: list[str]) -> None:
    """chunk.vec_row = index row of any chunk with the same norm_sha (only where still NULL)."""
    con.register("_ids", pa.table({"chunk_id": ids, "row": list(range(len(ids)))}))
    con.execute("""CREATE OR REPLACE TEMP TABLE _sha_row AS
        SELECT c.norm_sha, min(v.row) AS row FROM _ids v JOIN chunk c USING (chunk_id) GROUP BY c.norm_sha""")
    con.execute("""UPDATE chunk SET vec_row = s.row FROM _sha_row s
        WHERE chunk.vec_row IS NULL AND chunk.norm_sha = s.norm_sha""")
    con.commit()
    n_null = con.execute("SELECT count(*) FROM chunk WHERE vec_row IS NULL").fetchone()[0]
    print(f"linked; chunks still without vec_row: {n_null}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
