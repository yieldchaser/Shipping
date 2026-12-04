"""Stage 6: track record — who called it right (W1).

For each (source, segment) with >= MIN_WEEKS scored outlook calls, compare the
broker's outlook sign against the realised log change of the matched rate
series over t+1 / t+4 / t+8 weeks. Reports sign hit-rate and Spearman
correlation (outlook vs realised change).

Rate series per segment (from scripts/sentiment/common.RATE_SERIES):
  Capesize/Panamax/Supramax/Handysize -> Baltic index points
  VLCC/Suezmax/Aframax -> fearnpulse route TCE
  MR/LR1 -> BCTI
  LNG -> fearnpulse LNG spot
  LPG -> fearnpulse VLGC spot
  Containers -> Drewry WCI

tone_now is NEVER used as a prediction; only outlook counts.

Writes data/sentiment/track_record.parquet.gz and data/sentiment/track_record.json.

Run:  python -m scripts.sentiment.track_record [--min-weeks 52]
"""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

import pandas as pd

from scripts.sentiment.common import OUT, REPO

MIN_WEEKS = 52
HORIZONS = (1, 4, 8)

# segment -> (file_or_fearnpulse, date_col, val_col)
# values are read once, indexed by date.
RATE_FILES = {
    "Capesize": ("data/indices/cape_historical.csv", "Date", "Index"),
    "Panamax": ("data/indices/panama_historical.csv", "Date", "Index"),
    "Supramax": ("data/indices/suprama_historical.csv", "Date", "Index"),
    "Handysize": ("data/indices/handysize_historical.csv", "Date", "Index"),
    "VLCC": ("fearnpulse:TANK_VLCC_MEG_FEAST", "date", "rate"),
    "Suezmax": ("fearnpulse:TANK_SUEZMAX_WAFR_UKC", "date", "rate"),
    "Aframax": ("fearnpulse:TANK_AFRAMAX_CBS_USG", "date", "rate"),
    "MR/LR1": ("data/indices/cleantanker_historical.csv", "Date", "Index"),
    "LNG": ("fearnpulse:LNG_BROKER_SPOT_WEST_174K_2_STROKE", "date", "rate"),
    "LPG": ("fearnpulse:LPG_SPOT_VLGC_84_000_CBM", "date", "rate"),
    "Containers": ("data/indices/drewry_wci_historical.csv", "date", "composite_index"),
}


def _load_fearnpulse(codes: list[str]) -> dict[str, pd.DataFrame]:
    """Stream the big CSV once, keep only the codes we need."""
    want = set(codes)
    rows = {c: [] for c in want}
    with open(REPO / "data" / "derived" / "fearnpulse_rates_full.csv",
              encoding="utf-8", errors="replace") as fh:
        r = csv.DictReader(fh)
        for row in r:
            if row["label"] in want:
                try:
                    rows[row["label"]].append((row["date"], float(row["rate"])))
                except ValueError:
                    continue
    out = {}
    for c, lst in rows.items():
        d = pd.DataFrame(lst, columns=["date", "rate"])
        d = d.sort_values("date").drop_duplicates("date")
        out[c] = d.set_index("date")["rate"]
    return out


def _load_rates() -> dict[str, pd.DataFrame]:
    """Load all realised rate series; returns {segment: Series(date->val)}."""
    series = {}
    fp_codes = [src.split(":", 1)[1] for src, _, _ in RATE_FILES.values()
                if src.startswith("fearnpulse:")]
    fp = _load_fearnpulse(fp_codes) if fp_codes else {}
    for seg, (src, dc, vc) in RATE_FILES.items():
        if src.startswith("fearnpulse:"):
            code = src.split(":", 1)[1]
            series[seg] = fp.get(code, pd.Series(dtype=float))
        else:
            p = REPO / src
            if not p.exists():
                series[seg] = pd.Series(dtype=float)
                continue
            df = pd.read_csv(p)
            df[dc] = df[dc].astype(str)
            nums = df[vc].astype(str).str.replace(",", "", regex=False)
            s = pd.to_numeric(nums, errors="coerce").dropna()
            s.index = df.loc[s.index, dc]
            s = s[~s.index.duplicated(keep="last")].sort_index()
            series[seg] = s
    return series


def _realised_change(rate: pd.Series, date_str: str, horizon_weeks: int) -> float | None:
    """Log change of `rate` from `date_str` to date_str + horizon_weeks (7d each)."""
    try:
        from datetime import datetime, timedelta
        d0 = datetime.strptime(str(date_str)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    # last value on or before d0
    ts = rate.index.astype(str)
    past = ts[ts <= str(date_str)[:10]]
    if past.empty:
        return None
    v0 = float(rate[past[-1]])
    d_target = d0 + timedelta(days=7 * horizon_weeks)
    target = str(d_target)
    fut = ts[ts >= target]
    if fut.empty:
        return None
    v1 = float(rate[fut[0]])
    if v0 <= 0 or v1 <= 0:
        return None
    return math.log(v1 / v0)


def build(scores: pd.DataFrame, min_weeks: int = MIN_WEEKS) -> tuple[pd.DataFrame, dict]:
    rates = _load_rates()

    # outlook rows with a horizon (assume weeks for the change window)
    d = scores[scores["outlook"].notna()].copy()
    if d.empty:
        return pd.DataFrame(), {}

    # aggregate per (source, segment, week): mean outlook
    d["iso"] = d["issue_date"].map(_iso)
    d = d.dropna(subset=["iso"])
    d["iy"] = d["iso"].map(lambda t: t[0])
    d["iw"] = d["iso"].map(lambda t: t[1])
    g = d.groupby(["source", "segment", "iy", "iw"], as_index=False).agg(
        outlook=("outlook", "mean"),
        n=("outlook", "count"),
        week_start=("issue_date", "min"),
    )

    recs = []
    for _, r in g.iterrows():
        src, seg, iy, iw = r["source"], r["segment"], r["iy"], r["iw"]
        rate = rates.get(seg, pd.Series(dtype=float))
        if rate.empty:
            continue
        date = r["week_start"]
        for h in HORIZONS:
            ch = _realised_change(rate, date, h)
            if ch is None:
                continue
            recs.append({"source": src, "segment": seg, "iy": iy, "iw": iw,
                         "week": f"{iy}-W{iw:02d}", "outlook": r["outlook"],
                         "n": r["n"], "horizon_weeks": h, "realised_log": ch})

    tr = pd.DataFrame(recs)
    if tr.empty:
        return tr, {}

    # hit rate + spearman per (source, segment, horizon)
    results = []
    for (src, seg, h), grp in tr.groupby(["source", "segment", "horizon_weeks"]):
        if len(grp) < min_weeks:
            continue
        # hit rate: sign(outlook) == sign(realised)
        n = len(grp)
        hits = int((grp["outlook"].apply(lambda x: 1 if x > 0 else (-1 if x < 0 else 0))
                    == grp["realised_log"].apply(lambda x: 1 if x > 0 else (-1 if x < 0 else 0))).sum())
        spearman = grp["outlook"].corr(grp["realised_log"], method="spearman")
        results.append({"source": src, "segment": seg, "horizon_weeks": h,
                        "n_weeks": n, "hit_rate": hits / n,
                        "spearman": None if spearman is None or pd.isna(spearman) else round(float(spearman), 3),
                        "sign_corr": None})
    res = pd.DataFrame(results)
    if res.empty:
        return tr, {}

    # broker overall: mean hit across horizons 1/4/8
    overall = res.groupby("source").agg(
        n_segments=("segment", "nunique"),
        n_calls=("n_weeks", "sum"),
        mean_hit=("hit_rate", "mean"),
    ).reset_index().sort_values("mean_hit", ascending=False)
    summary = {
        "n_weeks_evaluated": int(tr.groupby(["source", "segment", "iy", "iw"]).ngroups),
        "brokers_ranked": int(res["source"].nunique()),
        "top_brokers": overall.head(10).to_dict("records"),
    }
    return res, summary


def _iso(date_str: str) -> tuple[int, int] | None:
    from datetime import datetime
    try:
        dt = datetime.strptime(str(date_str)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    y, w, _ = dt.isocalendar()
    return y, w


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-weeks", type=int, default=MIN_WEEKS)
    args = ap.parse_args()

    scores = pd.read_parquet(OUT / "scores.parquet.gz")
    res, summary = build(scores, min_weeks=args.min_weeks)
    res.to_parquet(OUT / "track_record.parquet.gz", compression="gzip", index=False)
    json.dump(summary, open(OUT / "track_record.json", "w", encoding="utf-8"),
              indent=2, ensure_ascii=False)
    print(f"track_record: {len(res)} broker-segment-horizon rows")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
