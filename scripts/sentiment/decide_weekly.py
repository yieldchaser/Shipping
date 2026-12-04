"""Weekly aggregation of decision-model unit scores (task W12-C part 2).

Reads data/sentiment/decision/unit_decisions.parquet. Groups by segment × ISO
week and writes:
  data/sentiment/decision/weekly.parquet

Columns:
  iso_year, iso_week, week_end (Friday), segment,
  tone_mean  = mean(p_bull - p_bear),
  dispersion = std of (p_bull - p_bear) across units,
  p_bottom_mean, p_peak_mean, p_turn_mean, p_forward_mean,
  n

Also prints a sanity check around two reference regimes:
  - 2023 H1 dry-bulk low (Capesize/Panamax/Supramax weekly p_bottom around Jan 2023)
  - 2021-10 dry-bulk high (weekly p_peak around Oct 2021)

Run: python -m scripts.sentiment.decide_weekly
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta

import pandas as pd

from scripts.sentiment.common import parse_iso_week

DECISION = __import__("pathlib").Path("data") / "sentiment" / "decision"
DRY = ("Capesize", "Panamax", "Supramax")


def _iso_week_end(y: int, w: int) -> str:
    d = datetime.strptime(f"{y}-W{w}-1", "%Y-W%W-%w")
    # ISO week starts Monday; week_end = Friday
    d = d - timedelta(days=d.weekday()) + timedelta(days=4)
    return d.strftime("%Y-%m-%d")


def main() -> int:
    units = pd.read_parquet(DECISION / "unit_decisions.parquet")
    df = units.copy()
    df["tone"] = df["p_bull"] - df["p_bear"]
    wk = df["issue_date"].map(parse_iso_week)
    df["iso_year"] = wk.map(lambda x: x[0] if x else None)
    df["iso_week"] = wk.map(lambda x: x[1] if x else None)
    df = df.dropna(subset=["iso_year", "iso_week"])

    agg = df.groupby(["iso_year", "iso_week", "segment"]).agg(
        n=("text_hash", "count"),
        tone_mean=("tone", "mean"),
        dispersion=("tone", "std"),
        p_bottom_mean=("p_bottom", "mean"),
        p_peak_mean=("p_peak", "mean"),
        p_turn_mean=("p_turn", "mean"),
        p_forward_mean=("p_forward", "mean"),
    ).reset_index()
    agg["week_end"] = [
        _iso_week_end(int(y), int(w))
        for y, w in zip(agg["iso_year"], agg["iso_week"])
    ]
    agg = agg.sort_values(["segment", "iso_year", "iso_week"]).reset_index(drop=True)
    out = DECISION / "weekly.parquet"
    agg.to_parquet(out, index=False)
    print(f"weekly.parquet: {len(agg)} rows -> {out}")

    # ---- sanity windows ----
    print("\n2023 H1 dry-bulk low — weekly p_bottom (peak = deepest bottom signal):")
    lo = agg[(agg["segment"].isin(DRY)) &
             ((agg["iso_year"] == 2023) & (agg["iso_week"] <= 26))].copy()
    lo = lo.sort_values("p_bottom_mean", ascending=False).head(8)
    print(lo[["segment", "iso_year", "iso_week", "week_end",
              "tone_mean", "p_bottom_mean", "n"]].to_string(index=False))

    print("\n2021-10 dry-bulk high — weekly p_peak:")
    hi = agg[(agg["segment"].isin(DRY)) & (agg["iso_year"] == 2021) &
             (agg["iso_week"].between(38, 47))].copy()
    hi = hi.sort_values("p_peak_mean", ascending=False).head(8)
    print(hi[["segment", "iso_year", "iso_week", "week_end",
              "tone_mean", "p_peak_mean", "n"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
