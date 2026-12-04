"""Build data/kb_site/health.json — Market Health v2 per segment.

Runs the pillar pipeline, adds composites (Dry Bulk BDI-weighted, Tanker
fleet-weighted, All Shipping mean), regime labels calibrated on the backtest
(see backtest.py), and writes the current week plus a 5-year weekly history
per segment and pillar.

Usage: python scripts/health/build_health.py [--out data/kb_site/health.json]

Anti-fabrication: every number comes from a file read by loaders/pillars.
A missing input makes the pillar null (n/a), never imputed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loaders as L  # noqa: E402
import pillars as P  # noqa: E402

# Regime cut-offs calibrated on the backtest (see backtest.py). These are
# score-percentile breakpoints; the backtest will refine them.
REGIME_CUTS = [
    (80.0, "Expansion"),
    (65.0, "Firm"),
    (50.0, "Neutral"),
    (35.0, "Soft"),
    (0.0, "Distress"),
]


def regime_label(score: float) -> str:
    if pd.isna(score):
        return "n/a"
    for cut, label in REGIME_CUTS:
        if score >= cut:
            return label
    return "Distress"


def composite_df(frames: dict[str, pd.DataFrame], members: dict[str, float]) -> pd.DataFrame:
    """Weighted composite score+pillars from member frames.

    For each member, its 'score' is a weighted mean of its own pillars
    (already 0-100). The composite score is the member-weighted mean of the
    member scores. Pillars are the member-weighted mean of the member pillar
    percentiles.

    Missing members are reweighted, not zero-filled: at each week the
    denominator is the sum of weights of the members that actually have a
    value, so a composite never drops history because one member is short.
    """
    idx = pd.DatetimeIndex([])
    for seg in members:
        if seg in frames:
            idx = idx.union(frames[seg].index)
    out = pd.DataFrame(index=idx)

    def _weighted_mean(col: str) -> pd.Series:
        parts = []
        w = []
        for seg, wt in members.items():
            if seg in frames and col in frames[seg] and frames[seg][col].notna().any():
                parts.append(frames[seg][col])
                w.append(wt)
        if not parts:
            return pd.Series(float("nan"), index=idx)
        mat = pd.concat(parts, axis=1)
        weights = pd.Series(w, index=mat.columns)
        num = mat.mul(weights, axis=1).sum(axis=1, min_count=1)
        den = mat.notna().mul(weights, axis=1).sum(axis=1)
        return num / den

    out["score"] = _weighted_mean("score")
    for col in P.WEIGHTS:
        s = _weighted_mean(col)
        if s.notna().any():
            out[col] = s
    return out


def build() -> dict:
    res = P.compute_all_pillars()
    frames = res["frames"]

    # Composites
    dry = composite_df(frames, P.BDI_WEIGHTS)
    tanker = composite_df(frames, P.TANKER_WEIGHTS)
    frames["dry_bulk"] = dry
    frames["tanker"] = tanker
    # Gas: mean of lng + vlgc
    gas = composite_df(frames, {"lng": 0.5, "vlgc": 0.5})
    frames["gas"] = gas
    # All Shipping: weighted composite of the four group composites. Members
    # missing in a week are reweighted, so history reaches as far back as the
    # longest member (dry), not only as far back as the shortest (container).
    all_shp = composite_df(frames, {
        "dry_bulk": 4, "tanker": 4, "gas": 2, "container": 1,
    })
    frames["all_shipping"] = all_shp

    # Final output structure
    meta_asof = {
        "rate": {seg: str(v.dropna().index[-1].date()) for seg, v in res["rates"].items()},
        "term_structure": {seg: str(v.dropna().index[-1].date()) for seg, v in res["terms"].items()},
        "asset_values": {seg: str(v.dropna().index[-1].date()) for seg, v in res["assets"].items()},
        "demand_flow": {seg: str(v.dropna().index[-1].date()) for seg, v in res["demand"].items()},
        "positioning": {seg: str(v.dropna().index[-1].date()) for seg, v in res["positioning"].items()},
    }
    # supply / broker_sentiment: snapshot, no history today
    meta_asof["supply"] = {}
    meta_asof["broker_sentiment"] = {}

    segments = {}
    now = L.now_utc()
    for seg, df in frames.items():
        scored = df.dropna(subset=["score"])
        if not len(scored):
            continue
        last = scored.iloc[-1]
        # last 5 years of weekly history (260 weeks), including current
        cutoff = last.name - pd.Timedelta(weeks=260)
        hist = scored[scored.index >= cutoff]
        n_missing = int(sum(1 for k in P.WEIGHTS
                            if k not in last.index or pd.isna(last.get(k))))

        prev_4w = scored.iloc[-5]["score"] if len(scored) >= 5 else float("nan")
        segments[seg] = {
            "label": seg.replace("_", " ").title(),
            "score": round(float(last["score"]), 1),
            "regime": regime_label(float(last["score"])),
            "score_4w_chg": round(float(last["score"] - prev_4w), 1),
            "pillars": {k: (round(float(v), 1) if pd.notna(v) else None)
                        for k, v in last.items() if k in P.WEIGHTS},
            "pillar_weights": dict(P.WEIGHTS),
            "n_missing_pillars": n_missing,
            "history": {
                "dates": [d.strftime("%Y-%m-%d") for d in hist.index],
                "score": [round(float(v), 1) for v in hist["score"]],
                "pillars": {
                    col: [round(float(v), 1) if pd.notna(v) else None
                          for v in hist[col]]
                    for col in P.WEIGHTS if col in hist.columns
                },
            },
        }

    out = {
        "generated_utc": str(now),
        "schema": "market_health_v2",
        "as_of": {
            "segments": {seg: str(frames[seg].dropna(subset=["score"]).index[-1].date())
                         for seg in frames if len(frames[seg].dropna(subset=["score"]))},
        },
        "pillar_meta": {
            "pillars": {k: {
                "weight": v,
                "description": {
                    "spot_momentum": "4w and 13w rate change percentiles",
                    "rate_level": "rate percentile vs its 10y history",
                    "term_structure": "short vs long TC ratio percentile",
                    "asset_values": "secondhand S&P 5y valuation percentile",
                    "supply": "orderbook % of fleet (snapshot)",
                    "demand_flow": "commodity flow momentum percentile",
                    "broker_sentiment": "broker outlook composite",
                    "positioning": "port congestion z-score percentile",
                }.get(k, ""),
            } for k, v in P.WEIGHTS.items()},
            "regime_cuts": REGIME_CUTS,
            "weights": P.WEIGHTS,
            "data_as_of": meta_asof,
        },
        "segments": segments,
    }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join("data", "kb_site", "health.json"))
    args = ap.parse_args()
    out = build()

    def _clean(o):
        # NaN/Infinity are not valid JSON for browsers (JSON.parse fails) —
        # emit null instead. Missing pillars are already None; this only
        # catches float NaN left over from short/no-history segments.
        if isinstance(o, dict):
            return {k: _clean(v) for k, v in o.items()}
        if isinstance(o, list):
            return [_clean(v) for v in o]
        if isinstance(o, float):
            if o != o or o in (float("inf"), float("-inf")):
                return None
        return o

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(_clean(out), f, indent=1)
    print(f"wrote {args.out} ({os.path.getsize(args.out)} bytes)")
    for seg, d in out["segments"].items():
        print(f"  {seg:14s} {d['score']:6.1f} {d['regime']}")


if __name__ == "__main__":
    main()
