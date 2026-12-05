"""W14 — dense vectors with nvidia/nemotron-3.5-embed-1b (passage mode).

Builds a replacement for kb/state/vec (which was made with nemotron-3-embed-1b, now 410 Gone)
using the nemotron-3.5 model's **asymmetric** passage mode. Same rows, same order as the old
index: we reuse kb/state/vec/vec_rows.parquet (the representative chunk_id per distinct
norm_sha) so a later swap is just pointing `chunk.vec_row` at the new file. Text policy is
the p4a_embed policy: `(context_prefix or "") + " " + (body or "")`, stripped, cut to 12,000
chars.

Runtime: fixed blocks of 256 rows. `--workers` controls concurrency (default 1 to respect the
orchestrator's one-in-flight API budget; the NIM key tolerates 4, but the shared token pool
does not). Shared back-off on 429 (Retry-After if present, else exponential), retries on
5xx/timeouts. Output to a target dir:
  kb/state/vec_v35/            the real index (complete: false until the very end)
  vec_fp16.npy                 preallocated float16 memmap (np.lib.format.open_memmap)
  vec_rows.parquet             copy of the input row table (chunk_id list)
  meta.json                    model / input_type / dims / rows / built_utc / complete / skipped
  checkpoint.json              atomically rewritten after each flush: next_batch + stats
  progress.log                 rows/min lines

Content-safety: nemotron-3.5 returns HTTP 422 "input rejected by content safety screening"
for some SEC/financial texts the old model accepted. When a block 422s, we bisect until the
rejected single rows are isolated, embed the good remainder, zero-fill the rejected rows and
record their absolute row numbers in meta.json `skipped_rows`. Zero vectors rank last under
cosine so retrieval naturally ignores them; the eval filters them out.

Resumable: on restart it reads checkpoint.json and continues from the next unembedded block.
Texts are streamed from kb/state/kb.duckdb READ-ONLY (memory_limit 200MB, threads 1); we never
hold all texts. After the final flush, DuckDB is closed and os._exit(0) is called (known
numpy/duckdb teardown GIL crash).

Run:  python kb/p4a_embed_v35.py                 # full run, resumes from checkpoint
      python kb/p4a_embed_v35.py --rows 2000 --out kb/state/vec_v35_smoke   # smoke
      python kb/p4a_embed_v35.py --workers 4      # if the budget allows
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

import duckdb
import numpy as np
import pyarrow.parquet as pq
import yaml

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "kb/state/kb.duckdb"
VEC = ROOT / "kb/state/vec"                  # old index: source of row list
VEC_V35 = ROOT / "kb/state/vec_v35"          # default output dir for the full run

MODEL = "nvidia/nemotron-3.5-embed-1b"
INPUT_TYPE = "passage"
DIMS = 2048
URL = "https://integrate.api.nvidia.com/v1/embeddings"
BLOCK = 256             # rows per request
WORKERS = 1             # concurrent requests (orchestrator: at most 1 in flight)
MAX_CHARS = 12_000      # p4a_embed truncation policy
RETRY_5XX = [3, 8, 20, 45, 90]
PAUSE_MAX = 120


def log(msg: str) -> None:
    print(f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] {msg}", flush=True)


def progress(msg: str, out: Path) -> None:
    line = f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] {msg}"
    with (out / "progress.log").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    print(line, flush=True)


def api_key() -> str:
    cred = yaml.safe_load((Path(os.path.expanduser("~/.dsh/.credentials.yaml"))).read_text(encoding="utf-8"))
    return cred["refs"]["NVIDIA_API_KEY"]


def fetch_texts_block(con: duckdb.DuckDBPyConnection, ids: list[str]) -> list[str]:
    """Fetch one fixed block of chunk texts (READ-ONLY, memory_limit 200MB)."""
    marks = ",".join("?" * len(ids))
    rows = con.execute(
        f"SELECT chunk_id, context_prefix, body FROM chunk WHERE chunk_id IN ({marks})", ids
    ).fetchall()
    by = {r[0]: ((r[1] or "") + " " + (r[2] or "")).strip()[:MAX_CHARS] for r in rows}
    return [by.get(cid, "") for cid in ids]


def _post(batch: list[str], key: str, state: dict) -> np.ndarray:
    """POST one batch; returns the 2-D float32 matrix. Raises on HTTP/network errors."""
    body = json.dumps({
        "model": MODEL, "input": batch, "encoding_format": "float",
        "input_type": INPUT_TYPE, "dimensions": DIMS}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json",
        "User-Agent": "shipping-kb/1.0"})
    with urllib.request.urlopen(req, timeout=300) as fh:
        data = json.loads(fh.read().decode())
    vecs = np.asarray([d["embedding"] for d in data["data"]], dtype=np.float32)
    if vecs.shape != (len(batch), DIMS):
        raise ValueError(f"unexpected shape {vecs.shape}")
    with state["lock"]:
        state["requests"] += 1
        state["tokens"] += int((data.get("usage") or {}).get("total_tokens") or 0)
    return vecs


def _call(batch: list[str], key: str, state: dict, attempt: int = 0) -> np.ndarray:
    """POST with retries. 422 is raised to the caller (content-safety); 429/5xx/timeouts retry."""
    try:
        return _post(batch, key, state)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode()[:300]
        with state["lock"]:
            state["errors"] += 1
        if exc.code == 422:
            raise
        if exc.code == 429:
            retry_after = exc.headers.get("Retry-After")
            try:
                pause = min(int(float(retry_after)), PAUSE_MAX) if retry_after else min(PAUSE_MAX, 8 * 2 ** attempt)
            except (TypeError, ValueError):
                pause = min(PAUSE_MAX, 8 * 2 ** attempt)
            log(f"429 attempt {attempt}: sleeping {pause}s ({detail[:100]})")
            time.sleep(pause)
        else:
            log(f"HTTP {exc.code} attempt {attempt}: {detail[:140]}")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        with state["lock"]:
            state["errors"] += 1
        log(f"error attempt {attempt}: {str(exc)[:160]}")
    if attempt >= len(RETRY_5XX):
        raise RuntimeError("embedding request failed after retries")
    delay = RETRY_5XX[attempt]
    time.sleep(delay)
    return _call(batch, key, state, attempt + 1)


def embed_block(batch: list[str], key: str, state: dict) -> tuple[np.ndarray, list[int]]:
    """Embed one fixed block, returning (vecs, bad_indices_within_batch).

    nemotron-3.5's safety filter 422s some SEC/financial texts. A 422 on a whole block means
    *some* input in it was rejected; bisect until the rejected single rows are isolated, embed
    the good remainder, zero-fill the rejected rows. The caller records absolute row numbers.
    """
    try:
        return _call(batch, key, state), []
    except urllib.error.HTTPError as exc:
        if exc.code != 422:
            raise
        if len(batch) == 1:
            # single rejected text -> zero-fill (recorded as a skipped row by the caller)
            return np.zeros((1, DIMS), dtype=np.float32), [0]
        half = len(batch) // 2
        va, ba = embed_block(batch[:half], key, state)
        vb, bb = embed_block(batch[half:], key, state)
        bad = sorted(set(ba) | {i + half for i in bb})
        vecs = np.vstack([va, vb])
        for i in bad:
            vecs[i] = 0.0
        return vecs, bad


def load_checkpoint(out: Path) -> tuple[int, dict]:
    f = out / "checkpoint.json"
    if f.exists():
        d = json.loads(f.read_text(encoding="utf-8"))
        return int(d.get("next_batch", 0)), d
    return 0, {}


def save_checkpoint(out: Path, next_batch: int, state: dict) -> None:
    tmp = out / "checkpoint.json.tmp"
    tmp.write_text(json.dumps({
        "next_batch": next_batch, "model": MODEL, "input_type": INPUT_TYPE, "dims": DIMS,
        "block": BLOCK, "requests": state.get("requests", 0), "tokens": state.get("tokens", 0),
        "errors": state.get("errors", 0),
        "updated": time.strftime("%Y-%m-%dT%H:%M:%S")}), encoding="utf-8")
    tmp.replace(out / "checkpoint.json")   # atomic on the same volume


def write_meta(out: Path, n_rows: int, complete: bool, skipped: list[int] | None = None) -> None:
    meta = {
        "model": MODEL, "input_type": INPUT_TYPE, "dims": DIMS, "rows": n_rows,
        "dtype": "float16", "normalised": True, "complete": complete,
        "built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if skipped:
        meta["skipped_rows"] = skipped
    (out / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def run(rows_limit: int | None, out_dir: Path, workers: int) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    key = api_key()

    # ---- rows + order: copy vec_rows.parquet so the new index aligns 1:1 with the old ----
    src_rows = pq.read_table(VEC / "vec_rows.parquet")
    ids = src_rows.column("chunk_id").to_pylist()
    if rows_limit:
        ids = ids[:rows_limit]
    n = len(ids)
    pq.write_table(src_rows.slice(0, n), out_dir / "vec_rows.parquet")

    batches = [{"row0": start, "ids": ids[start:start + BLOCK]}
               for start in range(0, n, BLOCK)]
    skipped: list[int] = []
    write_meta(out_dir, n, False, skipped)
    log(f"{n:,} rows -> {len(batches):,} blocks of {BLOCK}, workers={workers}")

    vec_path = out_dir / "vec_fp16.npy"
    if vec_path.exists():
        mm = np.lib.format.open_memmap(vec_path, mode="r+")
        if mm.shape != (n, DIMS):
            raise SystemExit(f"existing memmap shape {mm.shape} != {(n, DIMS)}; delete {vec_path} to rebuild")
        log(f"resuming into existing memmap {mm.shape}")
    else:
        mm = np.lib.format.open_memmap(vec_path, mode="w+", dtype=np.float16, shape=(n, DIMS))
    mm.flush()

    start_batch, prior = load_checkpoint(out_dir)
    if start_batch:
        log(f"resume at block {start_batch:,}/{len(batches):,}")
    state = {"requests": 0, "tokens": 0, "errors": 0, "lock": Lock()}
    t0 = time.time()
    done = start_batch

    con = duckdb.connect(str(DB), read_only=True, config={"memory_limit": "200MB", "threads": "1"})

    def work(idx: int, texts: list[str]) -> tuple[int, np.ndarray]:
        # DB fetch happens in the main thread (submit); workers only do network + numpy.
        vecs, bad = embed_block(texts, key, state)
        with state["lock"]:
            for i in bad:
                skipped.append(batches[idx]["row0"] + i)
        vecs /= np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-9)
        return idx, vecs.astype(np.float16)

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            def submit(idx: int):
                texts = fetch_texts_block(con, batches[idx]["ids"])
                return pool.submit(work, idx, texts)
            pending = [submit(i) for i in range(start_batch, min(start_batch + workers * 2, len(batches)))]
            nxt = start_batch + workers * 2
            while pending:
                fut = pending.pop(0)
                idx, vecs = fut.result()
                row0 = batches[idx]["row0"]
                mm[row0:row0 + len(vecs)] = vecs
                done += 1
                if done % 10 == 0 or done == len(batches):
                    mm.flush()
                    save_checkpoint(out_dir, done, state)
                    write_meta(out_dir, n, False, skipped)
                if nxt < len(batches):
                    pending.append(submit(nxt))
                    nxt += 1
                if done % 40 == 0 or done == len(batches):
                    el = time.time() - t0
                    rate = (done - start_batch) / max(el, 1e-9)
                    left = (len(batches) - done) / max(rate, 1e-9)
                    msg = (f"block {done:,}/{len(batches):,} rows {row0 + len(vecs):,}/{n:,} "
                           f"{rate:.2f} block/s eta {left / 60:.1f} min "
                           f"errors {state.get('errors', 0)} reqs {state.get('requests', 0)}")
                    progress(msg, out_dir)
    finally:
        con.close()

    mm.flush()
    save_checkpoint(out_dir, done, state)
    write_meta(out_dir, n, True, skipped)
    wall = time.time() - t0
    res = {"model": MODEL, "input_type": INPUT_TYPE, "dims": DIMS, "rows": n,
           "blocks": len(batches), "requests": state.get("requests", 0) + int(prior.get("requests", 0)),
           "tokens": state.get("tokens", 0) + int(prior.get("tokens", 0)),
           "errors": state.get("errors", 0), "wall_seconds": round(wall, 1),
           "blocks_per_second": round((done - start_batch) / max(wall, 1e-9), 3),
           "skipped_rows": skipped, "vec_bytes": vec_path.stat().st_size,
           "provider": "NIM free tier", "phase": "W14", "complete": True}
    (out_dir / "p4a_embed_v35.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    log(f"done: {res['rows']:,} rows, {res['requests']:,} requests, {res['tokens']:,} tokens, "
        f"{res['vec_bytes'] / 1e9:.2f} GB, {wall / 60:.1f} min, skipped {len(skipped)}")
    os._exit(0)   # numpy + duckdb teardown GIL crash workaround


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=0, help="limit rows (smoke)")
    ap.add_argument("--out", type=Path, default=VEC_V35, help="output dir")
    ap.add_argument("--workers", type=int, default=WORKERS, help="concurrent requests")
    args = ap.parse_args()
    if args.workers < 1:
        ap.error("--workers must be >= 1")
    return run(args.rows or None, args.out, args.workers)


if __name__ == "__main__":
    raise SystemExit(main())
