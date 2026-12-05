"""Recompute capesize rate_level and the aggregate scores of Market Health v2
from the source/method stated in data/kb_site/health.json itself.

Valid when data files are unchanged since the last build_health.py run (CI
builds immediately before testing).
"""
import csv
import json
import os

import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _health():
    with open(os.path.join(ROOT, "data", "kb_site", "health.json"), encoding="utf-8") as f:
        return json.load(f)


def _pct_strict_less(series: pd.Series, window: int) -> float:
    cur = series.iloc[-1]
    prior = series.iloc[-(window + 1):-1]
    return float((prior < cur).sum() / len(prior) * 100.0)


def test_capesize_rate_level_reproducible_from_stated_source():
    cape = _health()["segments"]["capesize"]
    info = cape["pillar_info"]["rate_level"]
    loc = info["locator"]
    assert loc["file_format"] == "fearnpulse_csv"
    pts = {}
    with open(os.path.join(ROOT, info["source_path"]), encoding="utf-8",
              errors="replace", newline="") as f:
        for row in csv.DictReader(f):
            if row["label"] == loc["label"] and row["unit"] == loc["unit"]:
                try:
                    pts[pd.Timestamp(row["date"])] = float(str(row["rate"]).replace(",", ""))
                except ValueError:
                    continue
    daily = pd.Series(pts).sort_index()
    weekly = daily.resample("W-FRI").last().dropna()
    assert str(weekly.index[-1].date()) == info["week"]
    got = _pct_strict_less(weekly, info["window_weeks"])
    assert round(got, 1) == cape["pillars"]["rate_level"]


def test_aggregate_scores_reproducible_from_stated_members():
    segs = _health()["segments"]
    for name in ("dry_bulk", "tanker", "gas", "all_shipping"):
        agg = segs[name]["aggregate"]
        den = sum(m["weight"] for m in agg["members"])
        got = sum(m["weight"] * segs[m["segment"]]["score"] for m in agg["members"]) / den
        # member scores are published rounded to 0.1, so allow 0.1 of rounding drift
        assert abs(got - segs[name]["score"]) <= 0.1, name
        assert abs(agg["recomputed_score"] - segs[name]["score"]) <= 0.1, name


def test_pillar_counts_and_coverage_flag_consistent():
    for name, seg in _health()["segments"].items():
        n = sum(1 for v in seg["pillars"].values() if v is not None)
        assert seg["n_pillars"] == n, name
        if "aggregate" in seg:
            wmean = seg["aggregate"]["member_pillars_weighted_mean"]
            assert seg["coverage"] == ("low" if wmean < 4 else "ok"), name
        else:
            assert seg["coverage"] == ("low" if n < 4 else "ok"), name
