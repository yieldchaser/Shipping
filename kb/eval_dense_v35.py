"""W14 — dense-only recall@20: nemotron-3 (old) vs nemotron-3.5 (new) index.

Measures document-level recall@20 on the 27 doc-bearing items of the W2 subset
(`kb/state/p7/w2_subset.json`): for each item, the query is embedded with
`nvidia/nemotron-3.5-embed-1b` in **query** mode, the top-20 dense rows are taken from an
index, mapped back to chunk_ids, expanded to doc_ids, and a hit is scored when any gold
doc_id (item.sources[].doc_id) is in the returned set. BM25 is not used, so this isolates
the embedding-space recall of each index.

Both indices are read as read-only fp16 memmaps. The new index (kb/state/vec_v35) is only
usable once its meta.json says `complete`; until then the eval reports the old index alone.

Run:  python kb/eval_dense_v35.py                    # both indices (v35 if complete)
      python kb/eval_dense_v35.py --rows 6           # first 6 doc-bearing items (smoke)
      python kb/eval_dense_v35.py --index old        # force the old index
      python kb/eval_dense_v35.py --index new        # force the new index
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kb"))

from retrieve_hybrid import HybridRetriever  # noqa: E402

SUBSET = ROOT / "kb/state/p7/w2_subset.json"
OLD = ROOT / "kb/state/vec"
NEW = ROOT / "kb/state/vec_v35"
TOPK = 20
DENSE_BLOCK = 4_000


def gold_docs(it: dict) -> set[str]:
    return {str(s["doc_id"]) for s in (it.get("sources") or [])
            if isinstance(s, dict) and s.get("doc_id")}


def load_items(max_items: int | None) -> list[dict]:
    sub = json.loads(SUBSET.read_text(encoding="utf-8"))
    items = sub["items"]
    doc_items = [it for it in items if gold_docs(it)]
    if max_items:
        doc_items = doc_items[:max_items]
    return doc_items


def dense_only_recall(vec_dir: Path, items: list[dict]) -> dict:
    """Dense-only recall@20 for each item against one index. Fresh retriever per call."""
    r = HybridRetriever(vec=vec_dir)
    per = []
    hits = 0
    t0 = time.time()
    try:
        for i, it in enumerate(items, 1):
            q = it["question"]
            qv = r.embed_query(q)                     # nemotron-3.5 query mode
            dn = r.dense(qv, k=TOPK)                  # top-20 dense rows
            vr_map = r.vec_row_chunks([vr for vr, _ in dn])
            cids = [cid for cids in vr_map.values() for cid in cids]
            docs = {x["doc_id"] for x in r.expand(cids) if x.get("doc_id")}
            gd = gold_docs(it)
            hit = bool(docs & gd)
            hits += hit
            per.append({"id": it["id"], "hit": hit, "gold_docs": len(gd),
                        "got_docs": len(docs), "type": it.get("type")})
            print(f"{i}/{len(items)} {it['id']} dense_hit={hit} gold={len(gd)} got={len(docs)}",
                  flush=True)
    finally:
        r.close()
    return {"n": len(items), "recall_at_20": round(hits / max(len(items), 1), 4),
            "hits": hits, "per": per, "elapsed_s": round(time.time() - t0, 1),
            "vec_dir": str(vec_dir)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=0, help="limit doc-bearing items (smoke)")
    ap.add_argument("--index", choices=("old", "new", "auto"), default="auto",
                    help="which index to evaluate (default auto: both when new is complete)")
    args = ap.parse_args()

    items = load_items(args.rows or None)
    print(f"{len(items)} doc-bearing items", flush=True)

    new_meta = NEW / "meta.json"
    new_complete = False
    if new_meta.exists():
        try:
            new_complete = bool(json.loads(new_meta.read_text(encoding="utf-8")).get("complete"))
        except (OSError, json.JSONDecodeError):
            new_complete = False

    results: dict = {}
    if args.index in ("old", "auto"):
        print("== old index (nemotron-3) ==", flush=True)
        results["old"] = dense_only_recall(OLD, items)
    if args.index in ("new", "auto"):
        if new_complete:
            print("== new index (nemotron-3.5) ==", flush=True)
            results["new"] = dense_only_recall(NEW, items)
        elif args.index == "new":
            print("ERROR: new index not complete; cannot eval", flush=True)
            return 1
        else:
            print("new index not complete yet; skipping (old only)", flush=True)

    out = {"topk": TOPK, "n_items": len(items), "built": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "results": results}
    rep = ROOT / "kb/reports/w14_dense_v35.json"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(json.dumps(out, indent=1), encoding="utf-8")
    for name, res in results.items():
        print(f"{name}: recall@20={res['recall_at_20']} ({res['hits']}/{res['n']}) "
              f"elapsed={res['elapsed_s']}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
