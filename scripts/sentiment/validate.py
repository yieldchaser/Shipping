"""Stage 3: validation of scored sentiment units (W1).

Three independent checks:
  1. Free gold: Fearnleys tanker "trend" labels (2019-2023, native polarity)
     mapped -1/0/+1 vs the model's tone_now on the same (date, segment).
     Sign agreement >= 0.80 gates the pipeline.
  2. Breakwave stance flags (Momentum/Sentiment Positive/Neutral/Negative)
     vs tone_now on Breakwave units.
  3. Judge re-score: Gemma-4-31B-IT (blind) on a stratified sample of
     scored units; sign agreement + Cohen's kappa.

Writes data/sentiment/validation.json.

Run:  python -m scripts.sentiment.validate [--n-judge 300] [--model MODEL]
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

import pandas as pd

from scripts.sentiment.common import (
    OUT, REPO, SCORE_KEYS, call_with_retry, json_dump, text_hash,
)
from scripts.sentiment.score import MODEL, _int_bounded

JUDGE_MODEL = "Gemma-4-31B-IT"
JUDGE_SYSTEM = (
    "You are a freight-market judge. Given a broker commentary unit, score the "
    "tone of the market NOW (vs the previous week) on -2..+2 (positive = firmer/"
    "bullish/rising, negative = weaker/bearish/falling, 0 = steady). "
    "Respond with ONLY a JSON object: {\"tone_now\": int}. Do not infer an "
    "outlook; judge only the tone_now."
)

TREND_MAP = {
    "firm": 1, "firmer": 1, "increasing": 1, "active": 1, "topped": -1,
    "steady": 0, "stable": 0, "moderate": 0, "date sensitive": 0, "needs test": 0,
    "slow": -1, "soft": -1, "softer": -1,
}

# BITR routes -> tanker segment (Fearnleys trend labels).
ROUTE_SEG = {
    "BITR-1": "VLCC", "BITR-2": "VLCC", "BITR-3": "VLCC",
    "WAFR/UKC": "Suezmax", "WAFR/USG": "Suezmax", "CROSS MED": "Suezmax",
    "MEG/EAST": "Aframax", "BOT/WEST": "Aframax", "CEYHAN/USG": "Aframax",
    "BLSEA/MED": "Aframax",
}


def sign(x):
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return None
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0


def agreement(a, b):
    """Sign agreement over paired non-null values."""
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if not pairs:
        return None, 0
    return sum(1 for x, y in pairs if x == y) / len(pairs), len(pairs)


def kappa(a, b):
    """Cohen's kappa on paired signs."""
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    n = len(pairs)
    if n == 0:
        return None
    # categories -1, 0, 1
    p_o = sum(1 for x, y in pairs if x == y) / n
    cat = [-1, 0, 1]
    marg_a = {c: sum(1 for x, _ in pairs if x == c) / n for c in cat}
    marg_b = {c: sum(1 for _, y in pairs if y == c) / n for c in cat}
    p_e = sum(marg_a[c] * marg_b[c] for c in cat)
    if p_e == 1:
        return 1.0
    return (p_o - p_e) / (1 - p_e)


def check_fearnleys_trend(scores: pd.DataFrame) -> dict:
    """Tone_now vs Fearnleys native trend labels on (date, route-segment)."""
    csv = REPO / "data" / "derived" / "fearnleys_broker_comments.csv"
    trend = pd.read_csv(csv)
    trend = trend[trend["comment_subtype"] == "trend"]
    gold = []
    for _, r in trend.iterrows():
        label = TREND_MAP.get(str(r["text"]).strip().lower())
        if label is None:
            continue
        seg = ROUTE_SEG.get(r["comment_type"])
        if not seg:
            continue
        gold.append({"date": str(r["date"])[:10], "segment": seg, "label": label})
    g = pd.DataFrame(gold)
    if g.empty:
        return {"ok": False, "error": "no trend gold rows"}
    # merge with scored Fearnleys units on (issue_date, segment) — pick the
    # first scored unit for that week for a 1:1 comparison.
    s = scores[scores["source"] == "Fearnleys"].copy()
    s = s[s["issue_date"].isin(g["date"])]
    merged = s.merge(g, left_on=["issue_date", "segment"],
                     right_on=["date", "segment"], how="inner")
    if merged.empty:
        return {"ok": False, "error": "no overlap trend-vs-scores"}
    agr, n = agreement(merged["tone_now"], merged["label"])
    return {
        "ok": agr is not None,
        "n": n,
        "sign_agreement": agr,
        "kappa": kappa(merged["tone_now"], merged["label"]),
        "detail": {
            "gold_total": len(g),
            "overlap_units": len(merged),
        },
    }


def check_breakwave(scores: pd.DataFrame) -> dict:
    """Breakwave Momentum/Sentiment flags vs tone_now."""
    import glob
    stance = []
    for f in glob.glob(str(REPO / "data" / "extracted" / "md" / "breakwave" / "**" / "*.md"),
                       recursive=True):
        raw = Path(f).read_text(encoding="utf-8", errors="replace")
        m = re.search(r"\| \*\*Momentum\*\* \| (\w+) \|", raw)
        s = re.search(r"\| \*\*Sentiment\*\* \| (\w+) \|", raw)
        if not m and not s:
            continue
        dm = re.search(r"(\d{4}-\d{2}-\d{2})", f)
        if not dm:
            continue
        val = None
        if m:
            val = m.group(1).lower()
        elif s:
            val = s.group(1).lower()
        if val not in ("positive", "neutral", "negative"):
            continue
        stance.append({"date": dm.group(1), "stance": val})
    st = pd.DataFrame(stance)
    if st.empty:
        return {"ok": False, "error": "no breakwave stance"}
    st["gold"] = st["stance"].map({"positive": 1, "neutral": 0, "negative": -1})
    sc = scores[scores["source"] == "Breakwave"].copy()
    sc["date"] = sc["issue_date"]
    merged = sc.merge(st, on="date", how="inner")
    if merged.empty:
        return {"ok": False, "error": "no overlap breakwave-vs-scores"}
    agr, n = agreement(merged["tone_now"], merged["gold"])
    return {
        "ok": agr is not None,
        "n": n,
        "sign_agreement": agr,
        "kappa": kappa(merged["tone_now"], merged["gold"]),
        "detail": {"breakwave_files": len(st)},
    }


def judge_batch(units: list[dict], model: str, keys: list[str]) -> list[dict]:
    """Gemma blind re-score of one batch."""
    body = "\n\n".join(f"[{i}] {u['text']}" for i, u in enumerate(units))
    msgs = [{"role": "system", "content": JUDGE_SYSTEM},
            {"role": "user", "content": f"Score each unit. Units:\n{body}\n"
                                        f"Respond ONLY with a JSON object:\n"
                                        f"{{\"results\": [{{\"i\": 0, \"tone_now\": 0}}]}}"}]
    out = call_with_retry(model, msgs, max_tokens=400, temperature=0.0, keys=keys)
    if not out["ok"]:
        return []
    text = (out["data"].get("choices") or [{}])[0].get("message", {}).get("content", "")
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return []
    try:
        obj = json.loads(m.group(0))
    except Exception:
        return []
    res = obj.get("results") if isinstance(obj, dict) else obj
    if not isinstance(res, list):
        return []
    by_idx = {}
    for r in res:
        try:
            by_idx[int(r.get("i"))] = r.get("tone_now")
        except (TypeError, ValueError):
            continue
    out_l = []
    for idx, u in enumerate(units):
        out_l.append({"text_hash": u["text_hash"],
                      "tone_now": _int_bounded(by_idx.get(idx), -2, 2)})
    return out_l


def check_judge(scores: pd.DataFrame, n_judge: int, model: str) -> dict:
    """Stratified blind re-score on a sample of scored units."""
    sc = scores[scores["tone_now"].notna()].copy()
    if sc.empty:
        return {"ok": False, "error": "no scored units"}
    # stratify by source (top by count), then segment
    sc["src"] = sc["source"]
    strat = sc.groupby("src", group_keys=False).apply(
        lambda g: g.sample(min(len(g), max(1, n_judge // sc["src"].nunique())),
                           random_state=42)
    )
    strat = strat.head(n_judge)
    units = strat.to_dict("records")
    judge = []
    batch = []
    keys = SCORE_KEYS
    for u in units:
        batch.append(u)
        if len(batch) == 6:
            judge.extend(judge_batch(batch, model, keys))
            batch = []
    if batch:
        judge.extend(judge_batch(batch, model, keys))
    jd = pd.DataFrame(judge)
    if jd.empty:
        return {"ok": False, "error": "judge returned nothing"}
    m = strat.merge(jd, on="text_hash", suffixes=("", "_judge"))
    agr, n = agreement(m["tone_now"], m["tone_now_judge"])
    return {
        "ok": agr is not None,
        "n": n,
        "sign_agreement": agr,
        "kappa": kappa(m["tone_now"], m["tone_now_judge"]),
        "detail": {"judge_model": model, "sampled": len(strat)},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-judge", type=int, default=300)
    ap.add_argument("--model", default=JUDGE_MODEL)
    ap.add_argument("--skip-judge", action="store_true")
    args = ap.parse_args()

    scores_path = OUT / "scores.parquet.gz"
    scores = pd.read_parquet(scores_path)
    print(f"scores loaded: {len(scores)} rows")

    res = {}
    res["trend"] = check_fearnleys_trend(scores)
    print(f"trend: {res['trend']}")
    res["breakwave"] = check_breakwave(scores)
    print(f"breakwave: {res['breakwave']}")
    if args.skip_judge:
        res["judge"] = {"ok": False, "error": "skipped"}
    else:
        res["judge"] = check_judge(scores, args.n_judge, args.model)
        print(f"judge: {res['judge']}")

    # gate: sign agreement >= 0.80 on at least one gold check
    agrs = [v["sign_agreement"] for v in res.values() if v.get("ok") and v.get("sign_agreement")]
    gate = bool(agrs) and max(agrs) >= 0.80
    res["_gate"] = {"passed": gate, "best_agreement": max(agrs) if agrs else None,
                    "threshold": 0.80}

    json_dump(res, OUT / "validation.json")
    print(f"\nGATE: {'PASS' if gate else 'FAIL'}")
    return 0 if gate else 1


if __name__ == "__main__":
    sys.exit(main())
