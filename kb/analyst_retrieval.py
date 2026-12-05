"""W11 analyst retrieval: full-stack search for the analyst mode of `kb.ask`.

Owner directive 2026-12-05: analyst search must be the best possible retrieval, NOT a
BM25-only degrade. This module implements, for ONE market question:

1. **Multi-query expansion** — the LLM rewrites the question into 3-4 focused sub-queries
   (entities/segment, timeframe, mechanism, risk). Every arm runs per sub-query.
2. **Arms** — BM25 (FTS), dense (kb/retrieve_hybrid.py HybridRetriever over the 220k x 2048
   fp16 memmap, NVIDIA nemotron-3.5-embed query embedder), graph BFS (entity edges), and the
   structured layer rows (live series, sentiment, cycle/health/alerts, analogues, links,
   scorecard, library). Fused by RRF.
3. **Listwise LLM rerank** — one DeepSeek-V4-Flash call reranks the fused top ~40 down to the
   best 12-16, with recency weighting when the question asks "now/current".
4. **Dense stability** — the HybridRetriever (memmap + its DuckDB) is loaded ONCE per process
   and reused across all questions; OMP_NUM_THREADS=1; `close()` flushes the query cache and
   the DB connection; callers should `os._exit(0)` after flushing if the teardown GIL race
   persists.

Every returned hit carries `source` tags (`bm25`, `dense`, `graph`, `layer:<name>`) and the
per-arm contribution is reported, so the eval can show which arms produced the cited passages
and compare dense-on vs dense-off on the same 40 questions.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
KB_DIR = ROOT / "kb"

# Dense stability: numpy threads can thrash the 8 GB box when the memmap is hot.
os.environ.setdefault("OMP_NUM_THREADS", "1")

_RETRIEVER = None          # process-global HybridRetriever (memmap loaded once)
_RETRIEVER_LOCKED = False  # whether _RETRIEVER is safe to hand out

RRF_K = 60
SUBQ = 4          # max sub-queries per question
ARM_K = 120       # candidate cap per arm
FUSED_CAP = 200
RERANK_CANDIDATES = 40
RERANK_KEEP = 16


def _chat_default(model: str, messages: list[dict], max_tokens: int = 400):
    import ask as A
    return A._chat(model, messages, max_tokens=max_tokens)


def get_retriever(with_dense: bool = True):
    """Process-global HybridRetriever: load the memmap + DuckDB once, reuse forever.

    Dense-stability rule: the 220k x 2048 fp16 memmap is ~900 MB mapped; constructing a
    HybridRetriever per question would remap it 40 times and leak connections. This cache is
    the fix — one construction, N searches. `with_dense=False` skips the memmap (BM25-only,
    used by the dense-off eval baseline) so the two eval modes never share a cached retriever:
    the dense-on singleton keeps the memmap, the dense-off singleton is lightweight.
    """
    global _RETRIEVER, _RETRIEVER_LOCKED
    if _RETRIEVER is None or (with_dense and not _RETRIEVER.dims):
        if _RETRIEVER is not None:
            close_retriever()
        import retrieve_hybrid as RH
        _RETRIEVER = RH.HybridRetriever(with_dense=with_dense)
        _RETRIEVER_LOCKED = True
    return _RETRIEVER


def close_retriever() -> None:
    """Flush the query cache + close the DuckDB connection. Idempotent."""
    global _RETRIEVER, _RETRIEVER_LOCKED
    if _RETRIEVER is not None:
        try:
            _RETRIEVER.close()
        except Exception:  # noqa: BLE001 - close is best-effort
            pass
        _RETRIEVER = None
        _RETRIEVER_LOCKED = False


def _rrf(rank: int) -> float:
    return 1.0 / (RRF_K + rank)


# ---------------------------------------------------------------- multi-query
_MQ_SYSTEM = (
    "You expand a maritime-shipping question into 3-4 focused search sub-queries. "
    "Return JSON only: {\"subqueries\":[\"...\"]}. "
    "Each sub-query should isolate ONE angle: the asset/segment, the timeframe or "
    "'current' state, the mechanism (supply/demand/orderbook/rates), and the risk. "
    "Use the vocabulary of shipping markets (BCI, TC rates, orderbook, secondhand, scrap, "
    "sentiment, cycle, outlook).")

def _expand_queries_llm(question: str, segment: str, model: str, chat) -> list[str]:
    user = (f"Question: {question}\nSegment: {segment}\n"
            "Write 3-4 search sub-queries that would each find a different kind of evidence "
            "about this market question.")
    try:
        text, _usage, _cost = chat(model, [{"role": "system", "content": _MQ_SYSTEM},
                                           {"role": "user", "content": user}], 300)
        raw: dict = {}
        m = re.search(r"\{.*\}", text or "", re.S)
        if m:
            try:
                raw = json.loads(m.group(0))
            except Exception:  # noqa: BLE001 - try the array form below
                pass
        if not isinstance(raw, dict) or not raw.get("subqueries"):
            m = re.search(r"\[.*\]", text or "", re.S)
            if m:
                try:
                    arr = json.loads(m.group(0))
                    if isinstance(arr, list):
                        raw = {"subqueries": arr}
                except Exception:  # noqa: BLE001 - unparseable
                    return []
        subs = [str(s).strip() for s in raw.get("subqueries", []) if str(s).strip()]
        return subs[:SUBQ]
    except Exception:  # noqa: BLE001 - LLM expansion is optional
        return []


def expand_queries(question: str, segment: str, model: str, chat=None) -> list[str]:
    """Sub-query expansion for the question. Falls back to deterministic angles."""
    chat = chat or _chat_default
    subs = _expand_queries_llm(question, segment, model, chat)
    if subs:
        return subs
    seg = segment or "shipping"
    return [
        f"{seg} current rates and market levels",
        f"{seg} orderbook supply demand outlook",
        f"{seg} broker sentiment and cycle position",
        f"{seg} risks and what would change the view",
    ]


# ---------------------------------------------------------------- arms
def _bm25_arm(rh, query: str, filters: dict | None) -> list[tuple[str, float, str]]:
    try:
        rows = rh.bm25(query, filters, ARM_K)
        return [(cid, score, "bm25") for cid, score in rows]
    except Exception:  # noqa: BLE001 - arm failure degrades to nothing
        return []


def _dense_arm(rh, query: str, filters: dict | None) -> list[tuple[str, float, str]]:
    try:
        qvec = rh.embed_query(query)
        dns = rh.dense(qvec, filters, ARM_K)
        vr_map = rh.vec_row_chunks([vr for vr, _ in dns])
        out: list[tuple[str, float, str]] = []
        for vr, score in dns:
            for cid in vr_map.get(vr, [])[:3]:
                out.append((cid, score, "dense"))
        return out
    except Exception:  # noqa: BLE001
        return []


def _graph_arm(question: str, segment: str, filters: dict | None, k: int = 40,
               con=None) -> list[tuple[str, float, str]]:
    """Graph BFS: resolve segment/entity words to entity_ids, walk 1 hop, score by depth.

    Returns `(chunk_id, score, 'graph')` for chunks whose doc/entity intersects the graph
    neighbourhood. Cheap and bounded (hop 1, 400 nodes)."""
    try:
        import tools as T
        own = con is None
        con = con or T.connect()
        # resolve the segment + a few keywords to candidate entities
        cands: list[str] = []
        try:
            import resolve as RZ
            r = RZ.resolve_name(question, con, limit=6)
            cands = [x.get("entity_id") for x in (r or []) if isinstance(x, dict) and x.get("entity_id")]
        except Exception:  # noqa: BLE001
            pass
        if not cands and segment:
            q = ("SELECT entity_id FROM entity WHERE canonical_name ILIKE ? "
                 "OR type ILIKE ? LIMIT 5")
            try:
                cands = [r[0] for r in con.execute(
                    q, [f"%{segment}%", f"%{segment}%"]).fetchall()]
            except Exception:  # noqa: BLE001
                pass
        out: list[tuple[str, float, str]] = []
        seen: set[str] = set()
        for eid in cands[:5]:
            try:
                g = T.graph(eid, window=None, hops=1, con=con)
            except Exception:  # noqa: BLE001
                continue
            for n in g.get("nodes", []):
                nid = n.get("entity_id") or n.get("label") or ""
                depth = int(n.get("depth", 1) or 1)
                score = 1.0 / (depth + 1)
                if nid in seen:
                    continue
                seen.add(nid)
                # map entity -> its chunks via chunk.entity_ids (array col)
                rows = con.execute(
                    "SELECT chunk_id FROM chunk WHERE entity_ids IS NOT NULL AND "
                    "entity_ids::VARCHAR ILIKE ? LIMIT 8", [f"%{nid}%"]).fetchall()
                for (cid,) in rows:
                    out.append((cid, score, "graph"))
        if own:
            con.close()
        return out[:k]
    except Exception:  # noqa: BLE001 - graph arm degrades
        return []


def _layer_arm(segment: str, as_of: str | None) -> list[tuple[str, float, str]]:
    """Structured layer rows as 'passages' with their own cite handles.

    Each layer row is returned with its `site:` cite handle so the fused pool can carry it;
    the composer reads them from the tool results anyway, but tagging them here lets the
    per-arm report show how many cited passages came from the structured layers."""
    try:
        import tools as T
        out: list[tuple[str, float, str]] = []
        for tool, args in (("live", {"segment": segment}),
                           ("sentiment", {"segment": segment}),
                           ("cycle", {"segment": segment}),
                           ("analogues", {"segment": segment, "limit": 3}),
                           ("links", {"segment": segment, "limit": 5}),
                           ("scorecard", {"segment": segment, "limit": 4}),
                           ("library", {"limit": 4})):
            res = T.dispatch(tool, args)
            blob = json.dumps(res, ensure_ascii=False, default=str)
            if len(blob) > 40:
                out.append((f"layer:{tool}:{segment}", 2.0, f"layer:{tool}"))
        return out
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------- listwise rerank
_RR_SYSTEM = (
    "You rerank passages for a maritime-shipping analyst answer. Given the question and a "
    "numbered list of passages, return JSON only: {\"order\":[3,1,5,...]} with the indices "
    "of the best passages first, most useful for answering the question (facts with numbers "
    "and dates beat generic prose; recent beats stale for 'now/current' questions). "
    "Pick at most 16.")

def rerank_listwise(question: str, items: list[dict], model: str, chat=None,
                    recency_bias: bool = False) -> list[dict]:
    """LLM listwise rerank of `items` down to ~16, ordered by usefulness."""
    if not items:
        return []
    chat = chat or _chat_default
    try:
        numbered = "\n".join(f"{i+1}. {_passage_text(it)}" for i, it in enumerate(items[:RERANK_CANDIDATES]))
        user = (f"Question: {question}\n"
                + ("This is a 'now/current' question: prefer recent passages.\n" if recency_bias else "")
                + f"Passages:\n{numbered}")
        text, _usage, _cost = chat(model, [{"role": "system", "content": _RR_SYSTEM},
                                           {"role": "user", "content": user}], 300)
        m = re.search(r"\[.*\]", text or "", re.S)
        if not m:
            return items[:RERANK_KEEP]
        raw = json.loads(m.group(0))
        order = [int(i) - 1 for i in raw.get("order", []) if str(i).lstrip("-").isdigit()]
        seen, ranked = set(), []
        for idx in order:
            if 0 <= idx < len(items) and idx not in seen:
                seen.add(idx)
                ranked.append(items[idx])
            if len(ranked) >= RERANK_KEEP:
                break
        # fill any missing head items deterministically
        for idx in range(min(len(items), RERANK_CANDIDATES)):
            if idx not in seen:
                ranked.append(items[idx])
            if len(ranked) >= RERANK_KEEP:
                break
        return ranked[:RERANK_KEEP]
    except Exception:  # noqa: BLE001 - rerank degrades to fused order
        return items[:RERANK_KEEP]


def _passage_text(it: dict) -> str:
    if it.get("kind") == "layer":
        return it.get("text", "")[:400]
    body = it.get("body") or it.get("snippet") or ""
    return body[:400]


def _recency_bias(question: str) -> bool:
    return bool(re.search(r"\b(now|current|today|latest|right now|headed|outlook)\b",
                          (question or ""), re.I))


# ---------------------------------------------------------------- main entry
def analyst_search(question: str, segment: str, as_of: str | None = None,
                   model: str = "DeepSeek-V4-Flash", chat=None, con=None,
                   use_dense: bool = True) -> dict:
    """Full-stack retrieval for one market question.

    Returns `{hits, per_arm, timing, fused_n}` where each hit has a `source` tag and
    `expand()`-ready fields. `use_dense=False` gives the dense-off baseline on the same
    questions. This never calls the composer; it only retrieves.
    """
    t0 = time.time()
    filters = {"published_to": as_of} if as_of else None
    subs = expand_queries(question, segment, model, chat)
    arm: dict[str, list[tuple[str, float, str]]] = {"bm25": [], "dense": [], "graph": [],
                                                    "layer": [], "obs": []}
    rh = None
    try:
        # BM25 (FTS) runs in BOTH modes: dense-off still needs lexical retrieval, so the
        # retriever is built with_dense=use_dense (no 900 MB memmap when dense is off).
        rh = get_retriever(with_dense=use_dense)
    except Exception:  # noqa: BLE001 - retriever unavailable: graph/obs/layer arms only
        rh = None
    for q in subs:
        if rh is not None:
            arm["bm25"].extend(_bm25_arm(rh, q, filters))
            if use_dense:
                arm["dense"].extend(_dense_arm(rh, q, filters))
        arm["graph"].extend(_graph_arm(q, segment, filters, con=con))
        try:
            import tools as T
            res = T.observations(q, as_of=as_of, k=3, rows_k=6, con=con)
            for s in (res.get("matched_series") or []):
                for r in s.get("rows", [])[:4]:
                    arm["obs"].append((r.get("handle", ""), 3.0, "obs"))
        except Exception:  # noqa: BLE001
            pass
    arm["layer"].extend(_layer_arm(segment, as_of))
    per_arm = {k: len(v) for k, v in arm.items()}

    # RRF fuse all arms into a unique pool
    fused: dict[str, dict] = {}
    for akey, rows in arm.items():
        for rank, (cid, score, src) in enumerate(rows, 1):
            if not cid:
                continue
            e = fused.setdefault(cid, {"chunk_id": cid, "rrf": 0.0, "sources": [],
                                       "text": ""})
            e["rrf"] += _rrf(rank)
            e["sources"].append(src)
            e["text"] = _passage_text({"body": score}) if False else e["text"]
    ranked = sorted(fused.values(), key=lambda e: (-e["rrf"], e["chunk_id"]))[:FUSED_CAP]
    # attach text for rerank
    if rh is not None:
        ids = [e["chunk_id"] for e in ranked if not e["chunk_id"].startswith("layer:")]
        exp = rh.expand(ids, chars=900)
        by = {x["chunk_id"]: x for x in exp}
    else:
        by = {}
    for e in ranked:
        if e["chunk_id"].startswith("layer:"):
            e["text"] = e["chunk_id"]
            e["kind"] = "layer"
        else:
            x = by.get(e["chunk_id"]) or {}
            e.update({k: x.get(k) for k in ("doc_id", "path", "publisher", "doc_type",
                                            "published_at", "context_prefix", "body", "kind")})
            e["text"] = _passage_text(e)
    # listwise rerank with recency bias for now/current questions
    recency = _recency_bias(question)
    final = rerank_listwise(question, ranked, model, chat, recency_bias=recency)
    for e in final:
        e["recency_bias"] = recency
        e["sources"] = sorted(set(e.get("sources", [])))
    return {"query": question, "subqueries": subs, "hits": final,
            "per_arm": per_arm, "fused_n": len(ranked),
            "timing": {"total_s": round(time.time() - t0, 2)},
            "dense": use_dense}


def arm_breakdown(hits: list[dict]) -> dict:
    """Count how many of the kept hits were contributed by each arm."""
    counts: dict[str, int] = {}
    for h in hits or []:
        for s in h.get("sources", []):
            counts[s] = counts.get(s, 0) + 1
    return counts
