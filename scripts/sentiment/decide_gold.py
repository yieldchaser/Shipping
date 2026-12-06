"""Build gold sets for the AMD decision-model benchmark (task W12-B).

Two sets, saved to data/sentiment/decision/gold_*.parquet so the benchmark
script can rerun cheaply:

1. trend: 300-stratified sample of the Fearnleys tanker route trend rows
   (comment_type=CROSS MED/WAFR/USG/... , comment_subtype=trend, 2019-04..2023-04).
   Each row has the one-word native polarity label and the route as "state".

2. ratedir: 300 dry-bulk segment comments (Capesize/Panamax/Supramax) with the
   label = sign of the segment's own rate change over the comment week, from
   data/derived/fearnpulse_rates_full.csv (weekly Friday close).

Outputs (written by this module's main()):
  data/sentiment/decision/gold_trend.parquet
  data/sentiment/decision/gold_ratedir.parquet

No API calls here.
"""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

import pandas as pd

from scripts.sentiment.common import REPO, OUT

DECISION = OUT / "decision"

# Trend word -> 3-way polarity (native gold; no LLM).
TREND_MAP = {
    "firm": 1, "firmer": 1, "increasing": 1, "active": 1,
    "topped": -1,
    "steady": 0, "stable": 0, "moderate": 0, "date sensitive": 0, "needs test": 0,
    "slow": -1, "soft": -1, "softer": -1,
}
LABEL3_NAME = {1: "bullish", 0: "neutral", -1: "bearish"}

# Dry-bulk segment -> fearnpulse route.
ROUTE_MAP = {
    "Capesize": "Capesize (180 000 dwt)",
    "Panamax": "Panamax (75 000 dwt)",
    "Supramax": "Supramax (58 000 dwt)",
}


def trend_gold(n: int = 300, seed: int = 7) -> pd.DataFrame:
    csv = REPO / "data" / "derived" / "fearnleys_broker_comments.csv"
    df = pd.read_csv(csv)
    trend = df[df["comment_subtype"] == "trend"].copy()
    trend["label3"] = trend["text"].str.strip().str.lower().map(TREND_MAP)
    trend = trend[trend["label3"].notna()].copy()
    # State = the actual trend word ("Softer", "Steady", ...) with route context.
    trend["state"] = ("Route " + trend["comment_type"] + " trend: "
                      + trend["text"].str.strip())
    trend["tone_gold"] = trend["label3"].map(LABEL3_NAME)
    # stratified sample, balanced as well as the source allows
    rng = random.Random(seed)
    picks = []
    for label, grp in trend.groupby("label3"):
        grp = grp.sample(n=min(n // 3, len(grp)), random_state=rng.randint(0, 10 ** 6))
        picks.append(grp)
    out = pd.concat(picks).reset_index(drop=True)
    # fill up to n if a class is thin (bearish/bullish are smaller)
    if len(out) < n:
        rest = trend[~trend.index.isin(out.index)]
        out = pd.concat([out, rest.sample(n=n - len(out), random_state=seed)])
    out = out.sample(frac=1, random_state=seed).reset_index(drop=True)
    return out[["state", "tone_gold", "date", "comment_type"]].head(n).reset_index(drop=True)


def _weekly_rates() -> dict[str, pd.DataFrame]:
    fp = pd.read_csv(REPO / "data" / "derived" / "fearnpulse_rates_full.csv")
    fp = fp[fp["rate_type"] == "BULK"].copy()
    fp["date"] = pd.to_datetime(fp["date"])
    weekly = {}
    for seg, route in ROUTE_MAP.items():
        d = fp[fp["route"] == route].sort_values("date")
        d = d.set_index("date")["rate"].resample("W-FRI").last().dropna()
        weekly[seg] = d
    return weekly


def _label_from_change(chg: float) -> str | None:
    if chg is None or pd.isna(chg):
        return None
    if chg > 0.005:
        return "bullish"
    if chg < -0.005:
        return "bearish"
    return "neutral"


def ratedir_gold(n: int = 300, seed: int = 7) -> pd.DataFrame:
    units = pd.read_parquet(OUT / "units.parquet.gz")
    units["date"] = pd.to_datetime(units["issue_date"])
    units = units[units["segment"].isin(["Capesize", "Panamax", "Supramax"])].copy()
    weekly = _weekly_rates()

    # For each unit, find the rate level at the START of the comment week and at the
    # END (Friday close of the same ISO week). Label = sign of the week's change.
    rows = []
    for _, r in units.iterrows():
        seg = r["segment"]
        w = weekly[seg]
        d = r["date"].normalize()
        # week start (Monday) and week end (Friday)
        monday = (d - pd.Timedelta(days=d.weekday())).normalize()
        friday = monday + pd.Timedelta(days=4)
        # nearest Friday close <= friday (the week's close)
        wl = w[w.index <= friday]
        w0 = w[w.index <= monday]
        if len(wl) == 0 or len(w0) == 0:
            continue
        close = wl.iloc[-1]
        start = w0.iloc[-1]
        chg = (close - start) / start if start else None
        rows.append({
            "state": r["text"],
            "segment": seg,
            "issue_date": r["issue_date"],
            "tone_gold": _label_from_change(chg),
            "chg_week": chg,
            "rate_close": float(close),
        })
    df = pd.DataFrame(rows).dropna(subset=["tone_gold"])
    print(f"ratedir candidates: {len(rows)}, labelled: {len(df)}")
    # stratified by segment
    picks = []
    rng = random.Random(seed)
    per = max(1, n // 3)
    for seg in ["Capesize", "Panamax", "Supramax"]:
        g = df[df["segment"] == seg]
        if len(g):
            picks.append(g.sample(n=min(per, len(g)), random_state=rng.randint(0, 10 ** 6)))
    out = pd.concat(picks).reset_index(drop=True)
    if len(out) < n:
        rest = df[~df.index.isin(out.index)]
        out = pd.concat([out, rest.sample(n=n - len(out), random_state=seed)])
    return out[["state", "tone_gold", "segment", "issue_date", "chg_week"]].head(n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    DECISION.mkdir(parents=True, exist_ok=True)

    g1 = trend_gold(args.n, args.seed)
    p1 = DECISION / "gold_trend.parquet"
    g1.to_parquet(p1, index=False)
    print(f"gold_trend: {len(g1)} rows -> {p1}")
    print(g1["tone_gold"].value_counts().to_string())
    print()

    g2 = ratedir_gold(args.n, args.seed)
    p2 = DECISION / "gold_ratedir.parquet"
    g2.to_parquet(p2, index=False)
    print(f"gold_ratedir: {len(g2)} rows -> {p2}")
    print(g2["tone_gold"].value_counts().to_string())
    print(g2["segment"].value_counts().to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
