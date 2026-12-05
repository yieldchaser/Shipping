"""Build data/kb_site/health.json — Market Health v2 per segment.

Runs the pillar pipeline, adds composites (Dry Bulk BDI-weighted, Tanker
fleet-weighted, All Shipping mean), regime labels calibrated on the backtest
(see backtest.py), and writes the current week plus a 5-year weekly history
per segment and pillar.

Aggregate method (dry_bulk, tanker, gas, all_shipping): the aggregate SCORE is
the weighted mean of its member segments' scores (each already renormalised
over that member's own available pillars). The aggregate "pillars" are the
same weighted mean of member pillar percentiles and are descriptive only: the
score is NOT recomputed from them (members cover different pillars). The
members, weights and recomputed score are published under "aggregate".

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


GAS_WEIGHTS = {"lng": 0.5, "vlgc": 0.5}
ALL_SHIPPING_WEIGHTS = {"dry_bulk": 4, "tanker": 4, "gas": 2, "container": 1}
AGGREGATES = {
    "dry_bulk": P.BDI_WEIGHTS,
    "tanker": P.TANKER_WEIGHTS,
    "gas": GAS_WEIGHTS,
    "all_shipping": ALL_SHIPPING_WEIGHTS,
}
LOW_COVERAGE_PILLARS = 4   # fewer scored pillars than this -> "low" coverage

SUPPLY_NOTE = ("No orderbook/fleet time series exists in data/ (only point-in-time "
               "registry snapshots), so no own-history percentile can be computed "
               "and no threshold is invented; see supply_snapshot for the "
               "orderbook/fleet % as reported.")
NA_NOTES = {
    "term_structure": {
        "lng": "data/derived/time_charter_rates.csv has no LNG period-rate columns.",
        "vlgc": "data/derived/time_charter_rates.csv has no LPG period-rate columns.",
        "container": "data/derived/time_charter_rates.csv has no container period-rate columns.",
    },
    "asset_values": {
        "lng": "data/derived/vessel_valuations.csv carries only dry bulk and tanker S&P classes.",
        "vlgc": "data/derived/vessel_valuations.csv carries only dry bulk and tanker S&P classes.",
        "container": "data/derived/vessel_valuations.csv carries only dry bulk and tanker S&P classes.",
    },
    "positioning": {
        "vlgc": "port_stress_summary.json has an 'lpg' port class but it is not mapped to VLGC (not validated).",
        "container": "port_stress_summary.json has no container port class.",
    },
}

SUPPLY_CLASS = {
    "capesize": "Capesize", "panamax": "Panamax / Kamsarmax",
    "supramax": "Supramax / Ultramax", "handysize": "Handysize",
    "vlcc": "VLCC", "suezmax": "Suezmax", "aframax": "Aframax / LR2",
    "mr_clean": "MR2 Product Tanker", "lng": "LNG Carrier",
    "vlgc": "VLGC (Very Large Gas Carrier)",
}
SUPPLY_PATH = "data/supply/merchant_fleet_summary.json"


def supply_snapshots() -> dict:
    """Orderbook/fleet % per segment from the Signal Ocean registry snapshot."""
    full = os.path.join(L._repo_root(), SUPPLY_PATH)
    if not os.path.exists(full):
        return {}
    with open(full, encoding="utf-8", errors="replace") as f:
        d = json.load(f)
    as_of = str(d.get("generated_at", ""))[:10]
    by_cls = {c["vessel_segment"]: c for c in d.get("asset_classes", [])}
    out = {}
    for seg, cls in SUPPLY_CLASS.items():
        c = by_cls.get(cls)
        if not c or c.get("orderbook_to_fleet_pct") is None:
            continue
        out[seg] = {
            "orderbook_to_fleet_pct": c["orderbook_to_fleet_pct"],
            "active_vessel_count": c.get("active_vessel_count"),
            "vessel_class": cls,
            "as_of": as_of,
            "source_path": SUPPLY_PATH,
            "note": "snapshot, not scored (no history to rank against)",
        }
    return out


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


def _num(v):
    return round(float(v), 1) if pd.notna(v) else None


def _pillar_info(seg: str, pillar: str, value, week: str) -> dict:
    """Source / as-of / method for one scored pillar of a base segment."""
    reg = P.REGISTRY.get((pillar, seg), {})
    info = {"value": value, "week": week}
    as_of = reg.get("last_obs") or reg.get("last_obs_month")
    if as_of:
        info["as_of"] = as_of
    for k, v in reg.items():
        if k not in ("last_obs",):
            info[k] = v
    return info


def _null_note(seg: str, pillar: str) -> str:
    if pillar == "supply":
        return SUPPLY_NOTE
    if pillar == "demand_flow":
        return P.DEMAND_NA_NOTES.get(seg, "No defensible flow mapping for this segment.")
    if pillar == "broker_sentiment":
        return P.SENTIMENT_NOTES.get(
            seg, "No broker sentiment rows for this segment in data/kb_site/sentiment.json.")
    note = NA_NOTES.get(pillar, {}).get(seg)
    if note:
        return note
    return "No value at the as-of week (source series missing, stale or history too short)."


def build() -> dict:
    res = P.compute_all_pillars()
    frames = res["frames"]
    base_segs = list(frames.keys())

    # Composites
    dry = composite_df(frames, P.BDI_WEIGHTS)
    tanker = composite_df(frames, P.TANKER_WEIGHTS)
    frames["dry_bulk"] = dry
    frames["tanker"] = tanker
    # Gas: mean of lng + vlgc
    frames["gas"] = composite_df(frames, GAS_WEIGHTS)
    # All Shipping: weighted composite of the four group composites. Members
    # missing in a week are reweighted, so history reaches as far back as the
    # longest member (dry), not only as far back as the shortest (container).
    frames["all_shipping"] = composite_df(frames, ALL_SHIPPING_WEIGHTS)

    # Data as-of per pillar per base segment, from the provenance registry
    # (raw last observation date, not the Friday-resampled label).
    def _asof(pillar: str) -> dict:
        return {seg: (r.get("last_obs") or r.get("last_obs_month"))
                for (pl, seg), r in P.REGISTRY.items()
                if pl == pillar and (r.get("last_obs") or r.get("last_obs_month"))}

    supply = supply_snapshots()
    meta_asof = {
        "rate": _asof("rate_level"),
        "spot_momentum": _asof("spot_momentum"),
        "term_structure": _asof("term_structure"),
        "asset_values": _asof("asset_values"),
        "demand_flow": _asof("demand_flow"),
        "positioning": _asof("positioning"),
        "broker_sentiment": _asof("broker_sentiment"),
        "supply": {seg: s["as_of"] for seg, s in supply.items()},
    }

    segments = {}
    now = L.now_utc()
    last_rows = {}
    for seg, df in frames.items():
        scored = df.dropna(subset=["score"])
        if not len(scored):
            continue
        last_rows[seg] = scored.iloc[-1]

    for seg, df in frames.items():
        scored = df.dropna(subset=["score"])
        if not len(scored):
            continue
        last = last_rows[seg]
        week = str(last.name.date())
        # last 5 years of weekly history (260 weeks), including current
        cutoff = last.name - pd.Timedelta(weeks=260)
        hist = scored[scored.index >= cutoff]
        pillars = {k: _num(last.get(k)) for k in P.WEIGHTS}
        n_pillars = sum(1 for v in pillars.values() if v is not None)
        n_missing = len(P.WEIGHTS) - n_pillars

        prev_4w = scored.iloc[-5]["score"] if len(scored) >= 5 else float("nan")
        entry = {
            "label": seg.replace("_", " ").title(),
            "score": round(float(last["score"]), 1),
            "regime": regime_label(float(last["score"])),
            "score_4w_chg": round(float(last["score"] - prev_4w), 1),
            "pillars": pillars,
            "pillar_weights": dict(P.WEIGHTS),
            "n_pillars": n_pillars,
            "n_pillars_total": len(P.WEIGHTS),
            "coverage": "low" if n_pillars < LOW_COVERAGE_PILLARS else "ok",
            "n_missing_pillars": n_missing,
            "week": week,
        }
        info, notes = {}, {}
        if seg in AGGREGATES:
            members = AGGREGATES[seg]
            rows = []
            for m, w in members.items():
                if m not in frames:
                    continue
                ms = frames[m]["score"].get(last.name)
                if ms is not None and pd.notna(ms):
                    rows.append((m, w, float(ms), segments.get(m)))
            den = sum(w for _, w, _, _ in rows)
            recomputed = sum(w * s for _, w, s, _ in rows) / den if den else float("nan")
            entry["aggregate"] = {
                "method": ("score = weighted mean of member segment scores (weights "
                           "renormalised over members with a score); pillars shown are "
                           "the same weighted mean of member pillar percentiles, "
                           "descriptive only - the score is not recomputed from them "
                           "because members cover different pillars"),
                "members": [{"segment": m, "weight": w,
                             "effective_weight": round(w / den, 4),
                             "score": round(s, 1),
                             "n_pillars": (segments.get(m) or {}).get("n_pillars")}
                            for m, w, s, _ in rows],
                "recomputed_score": round(recomputed, 1),
            }
            for k in P.WEIGHTS:
                v = pillars[k]
                if v is None:
                    notes[k] = "No member segment has this pillar."
                    info[k] = {"value": None, "note": notes[k]}
                    continue
                contrib = [m for m, _, _, _ in rows
                           if (segments.get(m) or {}).get("pillars", {}).get(k) is not None]
                m_asof = [(segments[m]["pillar_info"][k] or {}).get("as_of") for m in contrib]
                m_asof = [x for x in m_asof if x]
                info[k] = {
                    "value": v, "week": week,
                    "method": "weighted mean of member pillar percentiles (members with this pillar)",
                    "source_path": "member segments (see their pillar_info)",
                    "members": contrib,
                    "as_of": min(m_asof) if m_asof else None,
                }
            wmean = sum(w * (segments.get(m) or {}).get("n_pillars", 0)
                        for m, w, _, _ in rows) / den
            entry["aggregate"]["member_pillars_weighted_mean"] = round(wmean, 2)
            # an aggregate is low coverage when its members are, not when the
            # union of their pillars happens to be wide
            entry["coverage"] = "low" if wmean < LOW_COVERAGE_PILLARS else "ok"
        else:
            for k in P.WEIGHTS:
                v = pillars[k]
                if v is None:
                    notes[k] = _null_note(seg, k)
                    info[k] = {"value": None, "note": notes[k]}
                else:
                    info[k] = _pillar_info(seg, k, v, week)
            if seg in supply:
                entry["supply_snapshot"] = supply[seg]
        entry["pillar_info"] = info
        entry["pillar_notes"] = notes
        entry["history"] = {
            "dates": [d.strftime("%Y-%m-%d") for d in hist.index],
            "score": [round(float(v), 1) for v in hist["score"]],
            "pillars": {
                col: [round(float(v), 1) if pd.notna(v) else None
                      for v in hist[col]]
                for col in P.WEIGHTS if col in hist.columns
            },
        }
        segments[seg] = entry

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
                    "spot_momentum": "mean of the 4w and 13w rate-change percentiles",
                    "rate_level": "weekly rate percentile vs the preceding 520 weekly values (see pillar_info per segment for the exact series)",
                    "term_structure": "short vs long TC ratio percentile",
                    "asset_values": "secondhand S&P 5y valuation percentile",
                    "supply": "orderbook % of fleet - not scored (no history); snapshot in supply_snapshot",
                    "demand_flow": "YoY of 3m-sum monthly cargo flow percentile (dry segments only)",
                    "broker_sentiment": "4-week mean broker tone percentile vs its trailing 5y (needs >=3 units over 4 weeks)",
                    "positioning": "port congestion z-score percentile",
                }.get(k, ""),
            } for k, v in P.WEIGHTS.items()},
            "regime_cuts": REGIME_CUTS,
            "weights": P.WEIGHTS,
            "low_coverage_below_pillars": LOW_COVERAGE_PILLARS,
            "score_method": ("score = sum(weight*pillar)/sum(weights of non-null pillars); "
                             "null pillars are reweighted away, never imputed; read the "
                             "score together with n_pillars"),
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
