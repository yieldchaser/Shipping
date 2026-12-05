"""Case studies for the KB site Cycle Lessons sub-tab (W9 task E).

One case study per labelled turning point from data/kb_site/cycle.json.
For each study:
  - the turn (segment, date, trough/peak, rate move around it)
  - what brokers said in the 12 weeks before and after (quotes from
    data/sentiment/units.parquet.gz, with source_ref links)
  - early / late / wrong: for each source, when its units turned
    direction (via the lexicon tone proxy) relative to the turn date
  - what Cycle Compass would have said walk-forward: the P(trough)/
    P(peak) path (already history in cycle.json, point-in-time) and
    its zone around the turn

The 2026 tanker rally is explicitly included (aframax peak 2026-03-27,
mr_clean peak 2026-04-24): start, size, peak in the rate data, and the
broker quote timeline.

Usage: python scripts/health/case_studies.py
Writes: data/kb_site/case_studies.json
"""
from __future__ import annotations

import json
import os
import re
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loaders as L  # noqa: E402
import pillars as P  # noqa: E402

# Sentiment segment names -> health segment slug (mirror alerts.py).
SENT_TO_SEG = {
    "Capesize": "capesize", "Panamax": "panamax", "Supramax": "supramax",
    "Handysize": "handysize", "VLCC": "vlcc", "Suezmax": "suezmax",
    "Aframax": "aframax", "MR/LR1": "mr_clean", "LNG": "lng",
    "LPG": "vlgc", "Containers": "container",
}
SEG_TO_SENT = {v: k for k, v in SENT_TO_SEG.items()}

WINDOW = pd.Timedelta(weeks=12)

# Simple directional lexicon for "early/late/wrong" — a unit is
# directionally-bullish if it has more bottom-family than peak-family hits.
BOTTOM_RE = re.compile(r"bottom|floor|oversold|capitulat|recover|rebound|upturn|firm|rally|surge", re.I)
PEAK_RE = re.compile(r"peak|top|topp|overheat|froth|bubble|correction|weaken|soften|ease|slip|slide", re.I)


def _clean(o):
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    if isinstance(o, float):
        if o != o or o in (float("inf"), float("-inf")):
            return None
    return o


def _unit_dir(text: str) -> float:
    """Direction of a unit: +1 net-bull, -1 net-bear, 0 neutral/mixed."""
    if not text:
        return 0.0
    nb = len(BOTTOM_RE.findall(text))
    npk = len(PEAK_RE.findall(text))
    if nb > npk:
        return 1.0
    if npk > nb:
        return -1.0
    return 0.0


def load_units() -> pd.DataFrame:
    p = os.path.join("data", "sentiment", "units.parquet.gz")
    if not os.path.exists(p):
        return pd.DataFrame()
    u = pd.read_parquet(p)
    u["date"] = pd.to_datetime(u["issue_date"], errors="coerce")
    return u.dropna(subset=["date"])


def _snippet(text: str, span: int = 200) -> str:
    return str(text)[:span].replace("\n", " ")


def _source_timeline(units: pd.DataFrame, seg: str, turn: pd.Timestamp) -> dict:
    """Per-source early/late/wrong vs a turn.

    For each source with >= 2 units in the 24w window, find the first week
    its 4w-smoothed lexicon direction sign opposes the post-turn rate move
    (for a trough: first bullish flip before/after the turn; for a peak:
    first bearish flip). early = flipped before the turn; late = after.
    """
    sub = units[(units["segment"] == seg) &
                (units["date"] >= turn - WINDOW) &
                (units["date"] <= turn + WINDOW)]
    if not len(sub):
        return {}
    sub = sub.copy()
    sub["dir"] = sub["text"].map(_unit_dir)
    out = {}
    for src, g in sub.groupby("source"):
        g = g.sort_values("date")
        if len(g) < 2:
            continue
        # smoothed direction
        g["sdir"] = g["dir"].rolling(4, min_periods=1).mean()
        # first time the smoothed direction becomes unambiguous
        pos_dates = g.loc[g["sdir"] >= 0.25, "date"]
        neg_dates = g.loc[g["sdir"] <= -0.25, "date"]
        out[src] = {
            "n_units": int(len(g)),
            "first_bull": str(pos_dates.min().date()) if len(pos_dates) else None,
            "first_bear": str(neg_dates.min().date()) if len(neg_dates) else None,
            "last_dir": round(float(g["sdir"].iloc[-1]), 2),
        }
    return out


def _broker_quotes(units: pd.DataFrame, seg: str, turn: pd.Timestamp,
                   phase: str, limit: int = 6) -> list[dict]:
    """Quotes from units in the 12w window around the turn.

    phase='before' -> turn-12w..turn; phase='after' -> turn..turn+12w.
    Quotes are ordered by recency to the turn and trimmed to 3.
    """
    if phase == "before":
        mask = (units["date"] >= turn - WINDOW) & (units["date"] <= turn)
    else:
        mask = (units["date"] > turn) & (units["date"] <= turn + WINDOW)
    sub = units[(units["segment"] == seg) & mask]
    if not len(sub):
        return []
    # nearest to the turn first (both phases), so quotes show the tone
    # closest to the turning point, not the window edge
    sub = sub.copy()
    sub["dist"] = (sub["date"] - turn).abs()
    sub = sub.sort_values("dist")
    rows = []
    for _, r in sub.head(limit).iterrows():
        rows.append({
            "date": str(r["date"].date()),
            "source": str(r["source"]),
            "source_ref": str(r["source_ref"]),
            "text": _snippet(r["text"]),
        })
    return rows


def _rate_around(rates: dict, slug: str, turn: pd.Timestamp) -> dict:
    """Rate start/size/end around the turn: level at -13w, turn, +13w."""
    r = rates.get(slug)
    if r is None:
        return {}
    r = r.dropna()
    if not len(r) or r.index[0] > turn or r.index[-1] < turn:
        return {}
    at = lambda d: float(r.asof(d)) if d >= r.index[0] else None  # noqa: E731
    t0 = at(turn - pd.Timedelta(weeks=13))
    t1 = at(turn)
    t2 = at(turn + pd.Timedelta(weeks=13))
    out = {"level_at_turn": round(t1, 1) if t1 else None}
    if t0:
        out["level_minus_13w"] = round(t0, 1)
        if t1:
            out["move_minus13_to_turn_pct"] = round((t1 / t0 - 1.0) * 100.0, 1)
    if t2 and t1:
        out["level_plus_13w"] = round(t2, 1)
        out["move_turn_to_plus13_pct"] = round((t2 / t1 - 1.0) * 100.0, 1)
    return out


def _cycle_view(cycle: dict, slug: str, turn: pd.Timestamp) -> dict:
    """What Cycle Compass showed walk-forward around the turn.

    Uses the point-in-time history (P_trough/P_peak/zone per week) from
    cycle.json, which is already walk-forward (train-on-past-only).
    """
    cs = cycle.get(slug) or {}
    hist = cs.get("history") or {}
    dates = pd.to_datetime(hist.get("dates") or [], errors="coerce")
    if not len(dates):
        return {}
    pts = hist.get("P_trough") or []
    pks = hist.get("P_peak") or []
    zones = hist.get("zone") or []
    lo, hi = turn - WINDOW, turn + WINDOW
    idx = [i for i, d in enumerate(dates) if lo <= d <= hi]
    if not idx:
        return {}
    rows = []
    for i in idx:
        rows.append({
            "date": str(dates[i].date()),
            "P_trough": pts[i] if i < len(pts) else None,
            "P_peak": pks[i] if i < len(pks) else None,
            "zone": zones[i] if i < len(zones) else None,
        })
    # just the turn-adjacent rows (sample if many)
    if len(rows) > 10:
        step = max(1, len(rows) // 10)
        rows = rows[::step]
    return {"model_used": cs.get("model_used"),
            "window": rows}


def build() -> dict:
    units = load_units()
    with open(os.path.join("data", "kb_site", "cycle.json"), encoding="utf-8") as f:
        cycle = json.load(f)
    rates = P.build_rate_series()

    case_studies = []
    for seg, cs in (cycle.get("segments") or {}).items():
        tp = cs.get("turning_points") or {}
        sent_seg = SEG_TO_SENT.get(seg)
        if not sent_seg:
            continue
        for label, dates in (("trough", tp.get("troughs") or []),
                             ("peak", tp.get("peaks") or [])):
            for dstr in dates:
                turn = pd.Timestamp(dstr)
                study = {
                    "segment": seg,
                    "segment_label": cs.get("label", seg),
                    "type": label,
                    "date": dstr,
                    "rate_around": _rate_around(rates, seg, turn),
                    "brokers_before": _broker_quotes(units, sent_seg, turn, "before"),
                    "brokers_after": _broker_quotes(units, sent_seg, turn, "after"),
                    "source_timeline": _source_timeline(units, sent_seg, turn),
                    "cycle_compass": _cycle_view(cycle.get("segments") or {}, seg, turn),
                }
                case_studies.append(study)

    # ---- 2026 tanker rally (spec-mandated) --------------------------------
    # aframax peak 2026-03-27 + mr_clean peak 2026-04-24, per cycle.json.
    rally = {"title": "2026 tanker rally",
             "segments": ["aframax", "mr_clean"],
             "start": None, "peak": None, "end": None,
             "size_pct": None, "narrative": "",
             "broker_timeline": []}
    leg_summaries = []
    for slug, peak in (("aframax", "2026-03-27"), ("mr_clean", "2026-04-24")):
        r = rates.get(slug)
        if r is None:
            continue
        r = r.dropna()
        r = r[(r.index >= "2025-10-01") & (r.index <= "2026-12-31")]
        if not len(r):
            continue
        pdate = pd.Timestamp(peak)
        level_at_peak = float(r.asof(pdate))
        # start = 13w before the peak
        start_d = pdate - pd.Timedelta(weeks=13)
        level_start = float(r.asof(start_d))
        if not level_start:
            continue
        size = (level_at_peak / level_start - 1.0) * 100.0
        # end = 13w after (or last available)
        end_d = pdate + pd.Timedelta(weeks=13)
        level_end = float(r.asof(end_d)) if end_d <= r.index[-1] else float(r.iloc[-1])
        end_pct = (level_end / level_at_peak - 1.0) * 100.0
        leg_summaries.append({
            "segment": slug, "start": str(start_d.date()), "peak": peak,
            "end": str(end_d.date()) if end_d <= r.index[-1] else str(r.index[-1].date()),
            "size_minus13_to_peak_pct": round(size, 1),
            "peak_to_end_pct": round(end_pct, 1),
        })
        rally["broker_timeline"].append({
            "segment": slug,
            "peak": peak,
            "level_at_peak": round(level_at_peak, 1),
            "size_minus13_to_peak_pct": round(size, 1),
            "peak_to_end_pct": round(end_pct, 1),
            "before": _broker_quotes(units, SEG_TO_SENT[slug], pdate, "before", 4),
            "after": _broker_quotes(units, SEG_TO_SENT[slug], pdate, "after", 4),
        })
    if leg_summaries:
        rally["start"] = min(x["start"] for x in leg_summaries)
        rally["peak"] = max(x["peak"] for x in leg_summaries)
        rally["end"] = max(x["end"] for x in leg_summaries)
        rally["size_pct"] = max(x["size_minus13_to_peak_pct"] for x in leg_summaries)
        rally["legs"] = leg_summaries
        parts = "; ".join(
            f"{x['segment']} +{x['size_minus13_to_peak_pct']}% to {x['peak']} "
            f"then {x['peak_to_end_pct']}% into {x['end']}" for x in leg_summaries)
        rally["narrative"] = (
            f"2026 tanker rally: {parts}. Both legs were labelled as peaks by "
            f"the cycle model; broker quotes before/after show how the tone "
            f"tracked (or missed) the turn — see timeline.")
    case_studies.append(rally)

    out = {
        "generated_utc": str(L.now_utc()),
        "schema": "case_studies_v1",
        "method": ("One study per labelled turning point from cycle.json; "
                   "broker quotes from sentiment units +-12 weeks; "
                   "source_timeline = per-source smoothed lexicon direction "
                   "vs the turn; cycle_compass = point-in-time walk-forward "
                   "P/zone history around the turn."),
        "n_studies": len(case_studies),
        "studies": case_studies,
    }
    os.makedirs("data/kb_site", exist_ok=True)
    with open(os.path.join("data", "kb_site", "case_studies.json"), "w",
              encoding="utf-8") as f:
        json.dump(_clean(out), f, indent=1, ensure_ascii=False)
    print(f"wrote data/kb_site/case_studies.json "
          f"({os.path.getsize(os.path.join('data','kb_site','case_studies.json'))} bytes)")
    print(f"n_studies={len(case_studies)} (incl 2026 tanker rally)")
    print(f"rally: {rally['narrative'] if rally['narrative'] else 'n/a'}")
    return out


def _sentiment_inputs_present() -> bool:
    """Sentiment units are produced by the local KB weekly runner (kb/run_weekly_local.ps1),
    not in CI. Without them this step must keep the last published JSON, never overwrite it."""
    return os.path.exists(os.path.join("data", "sentiment", "units.parquet.gz"))


if __name__ == "__main__":
    if not _sentiment_inputs_present():
        print("[case_studies] data/sentiment/units.parquet.gz missing (built by the local KB runner); keeping the last published JSON")
        raise SystemExit(0)
    build()
