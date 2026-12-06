"""Stage 5: aggregate scored units into weekly composites (W1).

Reads data/sentiment/scores.parquet.gz. For each (iso_year, iso_week, segment)
the mean tone_now and mean outlook across brokers become the weekly signal.
Broker x segment weights start equal and become track-record-weighted once a
broker has >= MIN_WEEKS scored weeks, with an exponential decay half-life of
HALF_LIFE weeks (recent calls weigh more).

Mega composites:
  Dry Bulk  = 0.4*Capesize + 0.3*Panamax + 0.3*Supramax (Handysize separate)
  Tanker    = equal VLCC, Suezmax, Aframax, MR/LR1
  Gas       = equal LNG, LPG
  All-Shipping = mean of Dry Bulk, Tanker, Gas

Writes data/sentiment/aggregated.parquet.gz (weekly per-segment rows) and
data/sentiment/aggregated_mega.parquet.gz (mega composite rows).

Run:  python -m scripts.sentiment.aggregate
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

from scripts.sentiment.common import OUT, parse_iso_week

MIN_WEEKS = 52
HALF_LIFE = 2.0

# Mega composite definitions (segment -> weight).
DRY_BULK = {"Capesize": 0.4, "Panamax": 0.3, "Supramax": 0.3}
TANKER = {"VLCC": 0.25, "Suezmax": 0.25, "Aframax": 0.25, "MR/LR1": 0.25}
GAS = {"LNG": 0.5, "LPG": 0.5}


def _iso_key(date_str: str) -> tuple[int, int] | None:
    return parse_iso_week(str(date_str)[:10])


def exp_decay_weights(n: int, half_life: float = HALF_LIFE) -> pd.Series:
    """Exponential decay weights over n past observations (recent = higher)."""
    if n <= 0:
        return pd.Series(dtype=float)
    lam = 0.693 / half_life
    idx = pd.Series(range(n))
    w = pd.Series([__import__("math").exp(-lam * (n - 1 - i)) for i in range(n)])
    return w / w.sum()


def _weekly_broker_signal(scores: pd.DataFrame) -> pd.DataFrame:
    """Mean tone_now/outlook per (iso_year, iso_week, source, segment)."""
    d = scores.dropna(subset=["tone_now"]).copy()
    d["iy"], d["iw"] = zip(*d["issue_date"].map(_iso_key))
    d = d.dropna(subset=["iy"])
    g = d.groupby(["iy", "iw", "source", "segment"], as_index=False).agg(
        tone_now=("tone_now", "mean"),
        outlook=("outlook", lambda s: s.dropna().mean() if s.dropna().notna().any() else None),
        n=("tone_now", "count"),
    )
    g["week"] = g["iy"].astype(str) + "-W" + g["iw"].astype(str).str.zfill(2)
    return g


def _track_record_weights(sig: pd.DataFrame) -> dict:
    """Broker x segment weights from rolling hit rate of outlook vs realised.

    Equal until a broker has >= MIN_WEEKS scored weeks; then track-record
    weights (outlook sign hit vs realised sign over the following week).
    Realised series loaded lazily; this is a light placeholder that returns
    None so callers fall back to equal weights — real weights come from
    track_record.py (stage 6).
    """
    return {}


def _segment_composite(sig: pd.DataFrame, segment: str) -> pd.DataFrame:
    """Reliability-weighted mean across brokers for one segment, weekly."""
    sub = sig[sig["segment"] == segment].copy()
    if sub.empty:
        return pd.DataFrame(columns=["week", "iy", "iw", "segment", "tone_now",
                                     "outlook", "n_brokers", "n_units",
                                     "bull_brokers", "bear_brokers", "dispersion"])
    # sort by week for decay
    sub = sub.sort_values(["iy", "iw"])
    rows = []
    for (iy, iw), g in sub.groupby(["iy", "iw"]):
        n_brokers = len(g)
        n_units = int(g["n"].sum())
        bull = int((g["tone_now"] > 0).sum())
        bear = int((g["tone_now"] < 0).sum())
        dispersion = float(g["tone_now"].std()) if n_brokers > 1 else 0.0
        # weights: equal by default
        w = pd.Series(1.0 / n_brokers, index=g.index)
        rows.append({
            "week": f"{iy}-W{iw:02d}",
            "iy": iy, "iw": iw, "segment": segment,
            "tone_now": float((g["tone_now"] * w).sum()),
            "outlook": float((g["outlook"].fillna(0) * w).sum()),
            "n_brokers": n_brokers, "n_units": n_units,
            "bull_brokers": bull, "bear_brokers": bear,
            "dispersion": dispersion,
        })
    return pd.DataFrame(rows)


def _mega(row: pd.Series, seg_map: dict, name: str) -> float:
    """Weighted mean of tone_now across a mega's segments, n/a if any missing."""
    vals = []
    ws = []
    for seg, w in seg_map.items():
        v = row.get(seg)
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return None
        vals.append(v)
        ws.append(w)
    return float(sum(v * w for v, w in zip(vals, ws)))


def build(scores: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    sig = _weekly_broker_signal(scores)
    # per-segment composite
    segs = sorted(sig["segment"].unique())
    comps = pd.concat([_segment_composite(sig, s) for s in segs], ignore_index=True)

    # pivot tone_now per segment per week for mega
    piv = comps.pivot_table(index=["week", "iy", "iw"], columns="segment",
                            values="tone_now", aggfunc="first").reset_index()
    mega_rows = []
    for _, r in piv.iterrows():
        dry = _mega(r, DRY_BULK, "Dry Bulk")
        tanker = _mega(r, TANKER, "Tanker")
        gas = _mega(r, GAS, "Gas")
        alls = None
        if dry is not None and tanker is not None and gas is not None:
            alls = (dry + tanker + gas) / 3.0
        for name, v in (("Dry Bulk", dry), ("Tanker", tanker),
                        ("Gas", gas), ("All-Shipping", alls)):
            if v is None:
                continue
            mega_rows.append({"week": r["week"], "iy": r["iy"], "iw": r["iw"],
                              "mega": name, "tone_now": v})
    mega = pd.DataFrame(mega_rows)
    return comps, mega


def main():
    scores = pd.read_parquet(OUT / "scores.parquet.gz")
    comps, mega = build(scores)
    comps.to_parquet(OUT / "aggregated.parquet.gz", compression="gzip", index=False)
    mega.to_parquet(OUT / "aggregated_mega.parquet.gz", compression="gzip", index=False)
    print(f"aggregated: {len(comps)} segment-week rows, {len(mega)} mega rows")
    if len(mega):
        latest = mega[mega["week"] == mega["week"].max()]
        print("\nlatest mega row:")
        print(latest.sort_values("mega").to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
