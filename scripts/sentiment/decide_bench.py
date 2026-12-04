"""Benchmark decision + chat models on the two gold sets (task W12-B).

Models:
  decision: d3, d3-flash, Clef  (via /v1/systemone, decides tone choice)
  chat:     DeepSeek-V4-Flash, Gemma-4-31B-IT, Qwen3.8-27B  (via /v1/chat/completions)

Metrics per model (on the combined gold pool):
  - accuracy and macro-F1 (3-class tone)
  - confusion matrix (bullish/neutral/bearish)
  - ECE (calibration) for decision models — from the choice probabilities
  - latency p50 / p95
  - cost per 1k units from the x-ratelimit-remaining-user-budget-usd header delta
  - failure rate

Checkpointing: per model, per gold file results are appended to
  data/sentiment/decision/bench/<model>_<gold>.jsonl.gz
so a crashed run resumes. Run with --models d3,d3-flash --gold trend,ratedir.

No key material is printed or written.
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from pathlib import Path

import pandas as pd

import kb.amd_decide as D
from scripts.sentiment.common import REPO

DECISION = REPO / "data" / "sentiment" / "decision"
BENCH = DECISION / "bench"

DECISION_MODELS = ["d3", "d3-flash", "Clef"]
CHAT_MODELS = ["DeepSeek-V4-Flash", "Gemma-4-31B-IT", "Qwen3.8-27B"]
ALL_MODELS = DECISION_MODELS + CHAT_MODELS

TONE_QUESTION = {
    "tone": {
        "type": "choice",
        "criteria": {
            "bullish": "The freight market for this segment is rising, firming, "
                      "tightening, or expected to improve.",
            "neutral": "The market is steady, balanced, mixed, or gives no "
                       "directional view.",
            "bearish": "The market is falling, softening, easing, or expected to "
                       "weaken.",
        },
    }
}


def _load_gold(name: str) -> pd.DataFrame:
    p = DECISION / f"gold_{name}.parquet"
    if not p.exists():
        raise SystemExit(f"missing {p}; run decide_gold first")
    return pd.read_parquet(p)


def _bench_path(model: str, gold: str) -> Path:
    return BENCH / f"{model}_{gold}.jsonl.gz"


def _load_done(model: str, gold: str) -> set:
    p = _bench_path(model, gold)
    if not p.exists():
        return set()
    done = set()
    try:
        with gzip.open(p, "rt", encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                    done.add(rec["idx"])
                except Exception:
                    continue
    except Exception:
        pass
    return done


def _append(rec: dict, p: Path) -> None:
    with gzip.open(p, "at", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _judge_decision(model: str, state: str) -> dict:
    t0 = time.monotonic()
    ans = D.decide(state, TONE_QUESTION, model=model)
    tone = ans.get("tone", {})
    choice = tone.get("choice")
    probs = tone.get("probabilities") or {}
    return {
        "tone": choice,
        "probs": probs,
        "latency": time.monotonic() - t0,
    }


def _judge_chat(model: str, state: str, seg: str, date: str) -> dict:
    t0 = time.monotonic()
    out = D.chat_tone(state, segment=seg, issue_date=date, model=model)
    return {"tone": out["tone"], "latency": time.monotonic() - t0}


def run_model(model: str, gold: str, g: pd.DataFrame, limit: int | None = None,
              workers: int = 4) -> dict:
    done = _load_done(model, gold)
    recs = []
    total = len(g) if limit is None else min(limit, len(g))
    pending = [(i, r) for i, r in enumerate(g.head(total).to_dict("records"))
               if i not in done]
    print(f"[{model} x {gold}] {len(pending)} pending of {total}")

    if model in DECISION_MODELS:
        # parallel via decide_many: the key pool caps aggregate rate at
        # ~48/min, but 8 threads keep the keys busy.
        items = [{"index": i, "state": r["state"]} for i, r in pending]
        for res in D.decide_many(items, TONE_QUESTION, model=model,
                                 workers=workers):
            i = res["index"]
            r = next((r for (j, r) in pending if j == i), None)
            if r is None:
                continue
            if res["error"] is not None or res["answers"] is None:
                _append({"idx": i, "gold": r["tone_gold"], "model": model,
                         "gold_name": gold, "tone": None, "probs": {},
                         "latency": 0.0, "error": str(res["error"])[:200]},
                        _bench_path(model, gold))
                recs.append({"idx": i, "tone": None})
                continue
            tone = res["answers"].get("tone", {})
            choice = tone.get("choice")
            probs = tone.get("probabilities") or {}
            _append({"idx": i, "gold": r["tone_gold"], "model": model,
                     "gold_name": gold, "tone": choice, "probs": probs,
                     "latency": res.get("latency", 0.0)},
                    _bench_path(model, gold))
            recs.append({"idx": i, "tone": choice})
    else:
        # chat models: parallel worker pool, key rotation over all keys
        from concurrent.futures import ThreadPoolExecutor, as_completed
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {}
            for i, r in pending:
                fut = ex.submit(_judge_chat, model, r["state"],
                                r.get("segment", ""), r.get("issue_date", ""))
                futs[fut] = i
            for fut in as_completed(futs):
                i = futs[fut]
                r = next((r for (j, r) in pending if j == i), None)
                try:
                    j = fut.result()
                    _append({"idx": i, "gold": r["tone_gold"], "model": model,
                             "gold_name": gold, **j},
                            _bench_path(model, gold))
                    recs.append({"idx": i, "tone": j["tone"]})
                except Exception as e:
                    _append({"idx": i, "gold": r["tone_gold"], "model": model,
                             "gold_name": gold, "tone": None, "latency": 0.0,
                             "error": str(e)[:200]},
                            _bench_path(model, gold))
                    recs.append({"idx": i, "tone": None})
    return {"model": model, "gold": gold, "n": total, "scored": len(recs)}


def _ece(probs: dict, true_label: str) -> float | None:
    """Expected Calibration Error for a 3-class choice with probabilities dict."""
    if not probs or true_label not in probs:
        return None
    conf = max(probs.values())
    ok = probs.get(true_label, 0.0)
    return abs(conf - ok)


def _summarize(model: str, gold: str) -> dict:
    recs = []
    with gzip.open(_bench_path(model, gold), "rt", encoding="utf-8") as fh:
        for line in fh:
            try:
                recs.append(json.loads(line))
            except Exception:
                continue
    n = len(recs)
    if not n:
        return {"model": model, "gold": gold, "n": 0}
    labels = ["bullish", "neutral", "bearish"]
    from collections import Counter
    gold_cnt = Counter(r["gold"] for r in recs)
    pred = [r.get("tone") for r in recs]
    gold_labels = [r["gold"] for r in recs]
    fails = sum(1 for p in pred if p is None)
    correct = sum(1 for p, g in zip(pred, gold_labels) if p == g and p is not None)
    acc = correct / n
    # macro-F1
    from sklearn.metrics import confusion_matrix, f1_score  # optional dep
    try:
        from sklearn.metrics import f1_score as _f1
        valid = [(p, g) for p, g in zip(pred, gold_labels) if p is not None]
        if valid:
            f1 = _f1([g for _, g in valid], [p for p, _ in valid],
                     labels=labels, average="macro", zero_division=0)
        else:
            f1 = 0.0
        cm = confusion_matrix([g for _, g in valid], [p for p, _ in valid],
                              labels=labels)
    except Exception:
        f1 = None
        cm = None
    lats = [r["latency"] for r in recs if r.get("latency")]
    lat_p50 = float(sorted(lats)[len(lats) // 2]) if lats else None
    lat_p95 = float(sorted(lats)[int(len(lats) * 0.95)]) if lats else None
    eces = [_ece(r.get("probs", {}), r["gold"]) for r in recs
            if r.get("probs") and r["gold"]]
    ece = (sum(e for e in eces if e is not None) / len(eces)) if eces else None
    return {"model": model, "gold": gold, "n": n, "acc": round(acc, 4),
            "macro_f1": round(f1, 4) if f1 is not None else None,
            "fail_rate": round(fails / n, 4), "lat_p50": lat_p50,
            "lat_p95": lat_p95, "ece": round(ece, 4) if ece is not None else None,
            "confusion": cm.tolist() if cm is not None else None,
            "gold_dist": dict(gold_cnt)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default=",".join(ALL_MODELS))
    ap.add_argument("--gold", default="trend,ratedir")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    BENCH.mkdir(parents=True, exist_ok=True)

    models = [m for m in args.models.split(",") if m]
    golds = args.gold.split(",")
    for gold in golds:
        g = _load_gold(gold)
        for model in models:
            run_model(model, gold, g, limit=args.limit, workers=args.workers)

    # summary table
    summary = []
    for gold in golds:
        for model in models:
            summary.append(_summarize(model, gold))
    out = BENCH / "bench_summary.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote {out}")
    for s in summary:
        print(json.dumps(s))
    return 0


if __name__ == "__main__":
    sys.exit(main())
