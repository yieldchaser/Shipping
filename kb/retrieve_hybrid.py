"""W2 hybrid retrieval: BM25 + dense (nemotron-3-embed-1b fp16 memmap) fused by RRF.

Reuses the P4a retriever (`kb/p4a_retrieve.py`) shape but fixes its three W2 limits:

1. **Query embedder.** P4a calls the NIM `nvidia/nemotron-3-embed-1b` endpoint, which
   returned HTTP 410 Gone on 2026-12-04. The stored 220k x 2048 fp16 vectors were built
   with that model, and the replacement `nvidia/nemotron-3.5-embed-1b` serves the same
   2048 dims but is **asymmetric**: it needs `input_type: "query"` (resp. `"passage"`).
   P4a's raw `nemotron-3-embed-1b` was symmetric. We emit `input_type=query`; the score
   quality vs the stored space is measured in `kb/reports/w2_ask_upgrade.md` (dense-only
   recall@20 on a 30-item gold probe: 17/30 = 0.57, and it ranks the SEC sections well).
2. **K clamp.** P4a/tools `search` clamped k to 50. The W2 candidate set is k=200 so the
   RRF pool carries more recall, then a deterministic lexical rerank (P4a's `lex_score`)
   reorders the fused head and `compose` sees 12-16 passages.
3. **DuckDB memory.** `Retriever` opens its own read-only connection with a 700 MB cap
   (same as `tools.connect`), so the answer engine never holds the vec memmap AND the DB
   in one unbounded process.

This module is deliberately dependency-light: numpy + duckdb + urllib only. It never
prints or stores keys.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "kb/state/kb.duckdb"
VEC = ROOT / "kb/state/vec"
VEC_V35 = ROOT / "kb/state/vec_v35"
CACHE = VEC / "query_cache.json"
EMBED_MODEL = "nvidia/nemotron-3.5-embed-1b"   # replaces nemotron-3-embed-1b (410 Gone)
EMBED_URL = "https://integrate.api.nvidia.com/v1/embeddings"


def resolve_vec_dir() -> Path:
    """Pick the dense index dir, best-available first.

    Order: $KB_VEC_DIR (explicit override) -> kb/state/vec_v35 (the W14 nemotron-3.5
    consistent index) **only if** its meta.json says `complete` and its row count matches
    the old index's row list -> kb/state/vec (the nemotron-3-embed-1b index, still
    queryable but degraded). The row-count match guarantees the 1:1 chunk_id alignment
    the dense arm assumes (`chunk.vec_row` indexes into vec_fp16.npy).
    """
    env = os.environ.get("KB_VEC_DIR")
    if env:
        return Path(env)
    m35 = VEC_V35 / "meta.json"
    if m35.exists():
        try:
            meta35 = json.loads(m35.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta35 = {}
        if meta35.get("complete") is True and meta35.get("rows"):
            old_rows = 0
            old_meta = VEC / "meta.json"
            if old_meta.exists():
                try:
                    old_rows = int(json.loads(old_meta.read_text(encoding="utf-8")).get("rows") or 0)
                except (OSError, json.JSONDecodeError):
                    old_rows = 0
            # appended indexes (kb/vec_v35_append.py) keep the old row order as their prefix
            base = int(meta35.get("base_rows") or meta35["rows"])
            if base == old_rows and int(meta35["rows"]) >= old_rows:
                return VEC_V35
    return VEC
ARM_K = 200          # candidate set per arm (was 150)
RRF_K = 60
DENSE_BLOCK = 4_000
RERANK_WINDOW = 60   # rerank the fused head (was 40)
CANDIDATE_K = 200    # fused pool before rerank
STOPWORDS = frozenset("""a an and are as at be by for from has have how in into is it its of on or
that the their then there these this to was were what when where which who why with""".split())
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9\.\-_/]*")


def content_tokens(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall((text or "").lower())
            if len(t) >= 2 and t not in STOPWORDS]


def lex_score(query_tokens: list[str], query_bigrams: set[tuple[str, str]], text: str) -> int:
    toks = content_tokens(text)
    tokset = set(toks)
    uniq = list(dict.fromkeys(query_tokens))
    found = sum(1 for t in uniq if t in tokset)
    bg = set(zip(toks, toks[1:]))
    return found + 2 * sum(1 for b in query_bigrams if b in bg)


def _nvidia_key() -> str:
    with open(os.path.expanduser("~/.dsh/.credentials.yaml"), encoding="utf-8") as fh:
        refs = (yaml.safe_load(fh) or {}).get("refs") or {}
    key = os.environ.get("NVIDIA_API_KEY") or refs.get("NVIDIA_API_KEY")
    if not key:
        raise RuntimeError("no NVIDIA_API_KEY (needed for the query embedder)")
    return key


class HybridRetriever:
    """BM25 + dense retrieval over the P4a vectors, fused by RRF, lexical rerank."""

    def __init__(self, db: Path = DB, vec: Path | None = None, read_only: bool = True,
                 with_dense: bool = True):
        # vec=None -> auto-resolve: $KB_VEC_DIR, else vec_v35 if complete & aligned, else vec.
        self.vec = (vec or resolve_vec_dir())
        self.con = __import__("duckdb").connect(str(db), read_only=read_only)
        self.con.execute("SET memory_limit='700MB'")
        self.con.execute("SET threads=2")
        try:
            self.con.execute("LOAD fts")
        except Exception:  # noqa: BLE001 - fts may already be loaded
            pass
        # `with_dense=False` gives a BM25-only retriever (no 900 MB fp16 memmap): the dense-off
        # eval baseline still needs FTS, so the memmap must NOT be mapped just to run BM25.
        self.mm = None
        self.dims = 0
        if with_dense:
            meta = json.loads((self.vec / "meta.json").read_text(encoding="utf-8"))
            self.dims = int(meta["dims"])
            self.mm = np.load(self.vec / "vec_fp16.npy", mmap_mode="r")
        # Query cache is keyed by (embedding model, index dir) so the v35 and old indices never
        # share vectors: the same query text embeds differently against nemotron-3.5 passage rows.
        self.cache_path = self.vec / f"query_cache_{EMBED_MODEL.replace('/', '_')}.json"
        self.qcache = json.loads(self.cache_path.read_text(encoding="utf-8")) if self.cache_path.exists() else {}
        self._qc_dirty = False

    def close(self) -> None:
        if self._qc_dirty:
            try:
                self.cache_path.write_text(json.dumps(self.qcache), encoding="utf-8")
            except OSError:
                pass
        self.con.close()

    # ---- arms -----------------------------------------------------------------
    def bm25(self, query: str, filters: dict | None = None, k: int = ARM_K) -> list[tuple[str, float]]:
        from tools import filter_sql
        where, params = filter_sql(filters)
        sql = (
            "SELECT chunk_id, score FROM ("
            "  SELECT c.chunk_id AS chunk_id, fts_main_chunk.match_bm25(c.chunk_id, ?) AS score"
            "  FROM chunk c JOIN document d USING (doc_id)"
            f"  WHERE {where}"
            ") WHERE score IS NOT NULL ORDER BY score DESC, chunk_id LIMIT ?"
        )
        try:
            return [(r[0], float(r[1])) for r in self.con.execute(sql, [query, *params, k]).fetchall()]
        except Exception as exc:  # noqa: BLE001 - fts missing -> ILIKE fallback
            terms = [t for t in re.findall(r"[a-z0-9]{3,}", query.lower())][:6]
            if not terms:
                return []
            like = " OR ".join(["c.body ILIKE ?"] * len(terms))
            rows = self.con.execute(
                "SELECT c.chunk_id, 0.0 FROM chunk c JOIN document d USING (doc_id)"
                f" WHERE {where} AND ({like}) LIMIT ?", [*params, *[f"%{t}%" for t in terms], k]).fetchall()
            return [(r[0], float(r[1])) for r in rows]

    def embed_query(self, query: str) -> np.ndarray:
        key = hashlib.sha256(query.encode()).hexdigest()[:24]
        if key in self.qcache:
            v = np.asarray(self.qcache[key], dtype=np.float32)
        else:
            v = self._embed_remote(query)
            self.qcache[key] = [round(float(x), 6) for x in v]
            self._qc_dirty = True
        return v / max(float(np.linalg.norm(v)), 1e-9)

    def _embed_remote(self, query: str) -> np.ndarray:
        body = json.dumps({"model": EMBED_MODEL, "input": [query],
                           "encoding_format": "float", "input_type": "query"}).encode()
        last = None
        for delay in (0, 3, 10, 30):
            if delay:
                time.sleep(delay)
            req = urllib.request.Request(EMBED_URL, data=body, headers={
                "Authorization": "Bearer " + _nvidia_key(), "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=120) as fh:
                    data = json.loads(fh.read().decode())
                return np.asarray(data["data"][0]["embedding"], dtype=np.float32)
            except Exception as exc:  # noqa: BLE001
                last = exc
        raise RuntimeError(f"query embedding failed: {last}")

    def eligible_rows(self, filters: dict | None) -> np.ndarray | None:
        if not filters:
            return None
        from tools import filter_sql
        where, params = filter_sql(filters)
        rows = self.con.execute(
            f"SELECT DISTINCT c.vec_row FROM chunk c JOIN document d USING (doc_id) "
            f"WHERE {where} AND c.vec_row IS NOT NULL", params).fetchall()
        return np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))

    def dense(self, qvec: np.ndarray, filters: dict | None = None, k: int = ARM_K) -> list[tuple[int, float]]:
        rows = self.eligible_rows(filters)
        if rows is None:
            rows = np.arange(self.mm.shape[0], dtype=np.int64)
        else:  # chunk.vec_row may point past an older/shorter index (rows appended later)
            rows = rows[rows < self.mm.shape[0]]
        if rows.size == 0:
            return []
        best_scores, best_rows = [], []
        for start in range(0, rows.size, DENSE_BLOCK):
            block = rows[start:start + DENSE_BLOCK]
            vecs = np.asarray(self.mm[block], dtype=np.float32)
            scores = vecs @ qvec
            take = min(k, scores.size)
            idx = np.argpartition(-scores, take - 1)[:take]
            best_scores.append(scores[idx])
            best_rows.append(block[idx])
        scores = np.concatenate(best_scores)
        rr = np.concatenate(best_rows)
        order = np.argsort(-scores)[:k]
        return [(int(rr[i]), float(scores[i])) for i in order]

    def vec_row_chunks(self, vec_rows: list[int]) -> dict[int, list[str]]:
        if not vec_rows:
            return {}
        marks = ",".join("?" * len(vec_rows))
        out: dict[int, list[str]] = {}
        for vr, cid in self.con.execute(
            f"SELECT vec_row, chunk_id FROM chunk WHERE vec_row IN ({marks})", vec_rows).fetchall():
            out.setdefault(int(vr), []).append(cid)
        return out

    def fuse(self, bm: list[tuple[str, float]], dn: list[tuple[int, float]],
             k: int = CANDIDATE_K) -> list[dict]:
        vr_map = self.vec_row_chunks([vr for vr, _ in dn])
        fused: dict[str, dict] = {}
        for rank, (cid, score) in enumerate(bm, 1):
            e = fused.setdefault(cid, {"chunk_id": cid, "rrf": 0.0, "bm25_rank": None,
                                       "dense_rank": None, "bm25_score": None, "dense_score": None})
            e["rrf"] += 1.0 / (RRF_K + rank)
            e["bm25_rank"] = rank
            e["bm25_score"] = round(score, 3)
        for rank, (vr, score) in enumerate(dn, 1):
            for cid in vr_map.get(vr, []):
                e = fused.setdefault(cid, {"chunk_id": cid, "rrf": 0.0, "bm25_rank": None,
                                           "dense_rank": None, "bm25_score": None, "dense_score": None})
                e["rrf"] += 1.0 / (RRF_K + rank)
                if e["dense_rank"] is None:
                    e["dense_rank"] = rank
                    e["dense_score"] = round(score, 4)
        return sorted(fused.values(), key=lambda e: (-e["rrf"], e["chunk_id"]))[:k]

    def rerank(self, query: str, fused: list[dict], keep: int = 16) -> list[dict]:
        cands = fused[:RERANK_WINDOW]
        if not cands:
            return []
        ids = [c["chunk_id"] for c in cands]
        marks = ",".join("?" * len(ids))
        texts = {r[0]: f"{r[1] or ''} {r[2] or ''}" for r in self.con.execute(
            f"SELECT chunk_id, context_prefix, body FROM chunk WHERE chunk_id IN ({marks})",
            ids).fetchall()}
        q_tokens = content_tokens(query)
        q_bigrams = set(zip(q_tokens, q_tokens[1:]))
        for e in cands:
            e["rerank_lex"] = lex_score(q_tokens, q_bigrams, texts.get(e["chunk_id"], ""))
        cands.sort(key=lambda e: (-e["rerank_lex"], -e["rrf"], e["chunk_id"]))
        return cands[:keep]

    def search(self, query: str, filters: dict | None = None, k: int = 16,
               use_dense: bool = True) -> dict:
        t0 = time.time()
        bm = self.bm25(query, filters, ARM_K)
        t_bm = time.time() - t0
        t1 = time.time()
        dn = self.dense(self.embed_query(query), filters, ARM_K) if use_dense else []
        t_dn = time.time() - t1
        t2 = time.time()
        fused = self.fuse(bm, dn, CANDIDATE_K)
        hits = self.rerank(query, fused, keep=k)
        t_rr = time.time() - t2
        return {"query": query, "filters": filters or {}, "hits": hits,
                "timing": {"bm25_s": round(t_bm, 2), "dense_s": round(t_dn, 2),
                           "rerank_s": round(t_rr, 2), "total_s": round(time.time() - t0, 2)},
                "arm_sizes": {"bm25": len(bm), "dense": len(dn)}}

    def expand(self, chunk_ids: list[str], chars: int = 900) -> list[dict]:
        if not chunk_ids:
            return []
        marks = ",".join("?" * len(chunk_ids))
        rows = self.con.execute(
            f"SELECT c.chunk_id, c.doc_id, d.path, d.publisher_id, d.doc_type, d.published_at, "
            f"c.kind, c.context_prefix, c.body FROM chunk c JOIN document d USING (doc_id) "
            f"WHERE c.chunk_id IN ({marks})", chunk_ids).fetchall()
        by = {r[0]: r for r in rows}
        out = []
        for cid in chunk_ids:
            r = by.get(cid)
            if not r:
                continue
            out.append({"chunk_id": r[0], "doc_id": r[1], "path": r[2], "publisher": r[3],
                        "doc_type": r[4], "published_at": str(r[5]), "kind": r[6],
                        "context_prefix": (r[7] or "")[:chars],
                        "body": (r[8] or "")[:chars]})
        return out


# ---------------------------------------------------------------- one-shot CLI
def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--top", type=int, default=16)
    ap.add_argument("--no-dense", action="store_true")
    args = ap.parse_args()
    r = HybridRetriever()
    try:
        res = r.search(args.query, k=args.top, use_dense=not args.no_dense)
        print(json.dumps(res["timing"]), json.dumps(res["arm_sizes"]))
        for h in res["hits"]:
            print(f"{h['rrf']:.4f} bm25={h['bm25_rank']} dense={h['dense_rank']} "
                  f"lex={h['rerank_lex']} {h['chunk_id']}")
    finally:
        r.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
