"""Bulk scoring of ALL sentiment units with the AMD decision models (task W12-C).

Reads data/sentiment/units.parquet.gz (22.8k+ units). For each unit (deduped by
text_hash), one systemone call asks 6 questions:
  tone    : choice bullish/neutral/bearish about the FREIGHT/EARNINGS outlook
  score   : 5-level score (very bearish .. very bullish)
  bottom  : noul — market bottoming / floor / oversold / buying opportunity
  peak    : noul — market peaking / overheated / due correction / time to sell
  turn    : noul — change of direction (turning point)
  forward : noul — contains a forward-looking view

Best decision model from the benchmark (default d3; fall back to d3-flash).
Writes, every CHECKPOINT units and on exit:
  data/sentiment/decision/unit_decisions.parquet
  data/sentiment/decision/unit_decisions_progress.log
Resumable: already-scored text_hashes are skipped (both from the checkpoint
parquet and from the sqlite decide cache).

Run: python -m scripts.sentiment.decide_bulk [--model d3] [--limit N] [--workers 8]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd

import kb.amd_decide as D
from scripts.sentiment.common import OUT, text_hash

DECISION = OUT / "decision"
OUT_PQ = DECISION / "unit_decisions.parquet"
LOG = DECISION / "unit_decisions_progress.log"
CHECKPOINT = 500

QUESTIONS = {
    "tone": {
        "type": "choice",
        "criteria": {
            "bullish": "The FREIGHT/EARNINGS outlook for this segment is rising, "
                       "firming, tightening, or expected to improve.",
            "neutral": "The market is steady, balanced, mixed, or gives no "
                       "directional view.",
            "bearish": "The market is falling, softening, easing, or expected "
                       "to weaken.",
        },
    },
    "score": {
        "type": "score",
        "criteria": ["very bearish", "bearish", "neutral", "bullish",
                     "very bullish"],
    },
    "bottom": {
        "type": "noul",
        "instructions": "True if the text suggests the market is bottoming, has "
                        "found a floor, is oversold/capitulating, or is a buying "
                        "opportunity.",
    },
    "peak": {
        "type": "noul",
        "instructions": "True if the text suggests the market is peaking, "
                        "overheated, frothy, due a correction, or a time to sell.",
    },
    "turn": {
        "type": "noul",
        "instructions": "True if the text describes a change of direction (a "
                        "turning point) in rates or sentiment.",
    },
    "forward": {
        "type": "noul",
        "instructions": "True if the text contains a forward-looking view "
                        "(expectation about the coming weeks/months).",
    },
}


def _log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _load_done() -> set:
    """text_hashes already present in the output parquet (resume)."""
    if not OUT_PQ.exists():
        return set()
    try:
        df = pd.read_parquet(OUT_PQ, columns=["text_hash"])
        return set(df["text_hash"].dropna().astype(str))
    except Exception:
        return set()


def _answers_to_row(r: dict) -> dict:
    ans = r["answers"] or {}
    tone = ans.get("tone", {}) or {}
    probs = tone.get("probabilities") or {}
    score = ans.get("score", {}) or {}
    sp = score.get("probabilities") or {}

    def _noul(name: str) -> float | None:
        q = ans.get(name, {}) or {}
        if isinstance(q, dict):
            p = q.get("noul")
            if p is None:
                p = (q.get("probabilities") or {}).get("yes")
            return round(float(p), 4) if p is not None else None
        return None

    return {
        "text_hash": r["text_hash"],
        "source": r["source"],
        "issue_date": r["issue_date"],
        "segment": r["segment"],
        "model": r["model"],
        "p_bull": round(float(probs.get("bullish", 0.0)), 4),
        "p_neu": round(float(probs.get("neutral", 0.0)), 4),
        "p_bear": round(float(probs.get("bearish", 0.0)), 4),
        "score_exp": round(float(score.get("score", 2.0)), 4),
        "p_bottom": _noul("bottom"),
        "p_peak": _noul("peak"),
        "p_turn": _noul("turn"),
        "p_forward": _noul("forward"),
        "scored_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _write_out(df: pd.DataFrame) -> None:
    df = df.sort_values(["issue_date", "text_hash"]).reset_index(drop=True)
    df.to_parquet(OUT_PQ, index=False)
    _log(f"checkpoint wrote {OUT_PQ} rows={len(df)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="d3")
    ap.add_argument("--fallback", default="d3-flash")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    DECISION.mkdir(parents=True, exist_ok=True)

    units = pd.read_parquet(OUT / "units.parquet.gz")
    units = units.drop_duplicates(subset=["text_hash"]).reset_index(drop=True)
    if args.limit:
        units = units.head(args.limit)
    _log(f"bulk scoring: {len(units)} units (model={args.model}, "
         f"fallback={args.fallback}, workers={args.workers})")

    done = _load_done()
    rows = []
    if done:
        # reload existing rows so we can keep appending
        try:
            old = pd.read_parquet(OUT_PQ)
            rows = old.to_dict("records")
        except Exception:
            rows = []
    _log(f"resume: {len(done)} already scored, {len(units) - len(done)} new")

    pending = units[~units["text_hash"].isin(done)].to_dict("records")
    items = [{"index": i, "text_hash": u["text_hash"], "state": u["text"]}
             for i, u in enumerate(pending)]
    scored = 0
    failed = 0
    for res in D.decide_many(items, QUESTIONS, model=args.model,
                             workers=args.workers):
        i = res["index"]
        u = pending[i]
        if res["error"] is not None or res["answers"] is None:
            failed += 1
            _log(f"FAIL idx={i} hash={u['text_hash'][:12]} "
                 f"err={str(res['error'])[:120]}")
            continue
        row = _answers_to_row({
            "text_hash": u["text_hash"], "source": u["source"],
            "issue_date": u["issue_date"], "segment": u["segment"],
            "model": args.model, "answers": res["answers"],
        })
        rows.append(row)
        scored += 1
        if scored % CHECKPOINT == 0:
            _write_out(pd.DataFrame(rows))
            _log(f"progress: {scored} scored, {failed} failed, "
                 f"pool={D._pool.stats()}")
            # drop the row buffer to a compact form periodically
            rows = pd.DataFrame(rows).to_dict("records")

    _write_out(pd.DataFrame(rows))
    _log(f"DONE: {scored} scored, {failed} failed, total rows {len(rows)}")
    _log(f"pool stats: {json.dumps(D._pool.stats())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
