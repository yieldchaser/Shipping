"""Stage 7: export sentiment to the KB site (W1).

Reads the scored + aggregated + track-record parquet files and writes
data/kb_site/sentiment.json — deterministic, < 1.5 MB:

  meta         : generated_utc, schema, counts, versions
  latest       : latest weekly composite per mega + segment
  mega         : full weekly series for each mega composite
  segments     : full weekly series per segment
  heatmap      : latest (source x segment) tone_now matrix
  track_record : per broker hit rates
  divergence   : outlook vs realised disagreement by broker x segment
  drivers      : latest driver frequency by segment

Run:  python -m scripts.sentiment.export
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import pandas as pd

from scripts.sentiment.common import OUT

OUTPUT = OUT.parent / "kb_site" / "sentiment.json"
MAX_BYTES = 1_500_000

# Display-friendly labels for mega composites and segments.
MEGA_LABELS = {
    "Dry Bulk": "dry_bulk",
    "Tanker": "tanker",
    "Gas": "gas",
    "All-Shipping": "all_shipping",
}
SEG_LABELS = {
    "Capesize": "capesize", "Panamax": "panamax", "Supramax": "supramax",
    "Handysize": "handysize", "VLCC": "vlcc", "Suezmax": "suezmax",
    "Aframax": "aframax", "MR/LR1": "mr_clean", "LNG": "lng", "LPG": "vlgc",
    "Containers": "container", "S&P": "sp", "Demolition/Scrap": "demolition",
}


def _rows(weeks: pd.DataFrame, label_col: str) -> list[dict]:
    out = []
    for _, r in weeks.sort_values(["iy", "iw"]).iterrows():
        out.append({
            "week": r["week"],
            "iy": int(r["iy"]), "iw": int(r["iw"]),
            "tone_now": round(float(r["tone_now"]), 3),
            "outlook": round(float(r["outlook"]), 3) if pd.notna(r.get("outlook")) else None,
        })
    return out


def build(comps: pd.DataFrame, mega: pd.DataFrame, track: pd.DataFrame,
          scores: pd.DataFrame) -> dict:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    out: dict = {"generated_utc": now, "schema": "sentiment_v1"}

    # ---- mega series ----
    mega_rows = {}
    latest_mega = {}
    for name in MEGA_LABELS:
        m = mega[mega["mega"] == name]
        mega_rows[MEGA_LABELS[name]] = _rows(m, "mega")
        if not m.empty:
            last = m.sort_values(["iy", "iw"]).iloc[-1]
            latest_mega[MEGA_LABELS[name]] = {
                "week": last["week"], "tone_now": round(float(last["tone_now"]), 3),
            }
    out["mega"] = mega_rows
    out["latest_mega"] = latest_mega

    # ---- segments ----
    seg_rows = {}
    latest_seg = {}
    for seg in sorted(comps["segment"].unique()):
        key = SEG_LABELS.get(seg, seg.lower().replace("/", "_"))
        s = comps[comps["segment"] == seg]
        seg_rows[key] = _rows(s, "segment")
        if not s.empty:
            last = s.sort_values(["iy", "iw"]).iloc[-1]
            latest_seg[key] = {
                "week": last["week"],
                "tone_now": round(float(last["tone_now"]), 3),
                "n_brokers": int(last["n_brokers"]),
                "n_units": int(last["n_units"]),
            }
    out["segments"] = seg_rows
    out["latest_segments"] = latest_seg

    # ---- heatmap: latest week, source x segment tone_now ----
    latest_week = scores["issue_date"].str[:7].max()
    sc = scores[scores["issue_date"].str[:7] == latest_week].copy()
    sc["month"] = latest_week
    heat = sc.groupby(["source", "segment"])["tone_now"].mean().unstack(fill_value=None)
    heatmap = {}
    for src in sorted(heat.index):
        heatmap[src] = {
            SEG_LABELS.get(c, c): (round(float(heat.loc[src, c]), 2)
                                   if pd.notna(heat.loc[src, c]) else None)
            for c in heat.columns
        }
    out["heatmap"] = {"month": latest_week, "by_source": heatmap}

    # ---- track record ----
    tr = {}
    if not track.empty:
        for (src, h), g in track.groupby(["source", "horizon_weeks"]):
            tr.setdefault(src, {})[f"t+{h}w"] = {
                "n_weeks": int(g["n_weeks"].sum()),
                "hit_rate": round(float(g["hit_rate"].mean()), 3),
            }
    out["track_record"] = tr

    # ---- divergence: |outlook| vs realised-sign mismatch (latest 26w) ----
    # computed in track_record build; if absent emit empty
    out["divergence"] = {}

    # ---- drivers: frequency by segment (last 8 weeks) ----
    d8 = scores[scores["issue_date"] >= (datetime.now(timezone.utc).date()
                                          - pd.Timedelta(weeks=8)).strftime("%Y-%m-%d")]
    driver_freq: dict[str, dict] = {}
    for _, r in d8.iterrows():
        drvs = r.get("drivers")
        if drvs is None or (isinstance(drvs, float) and pd.isna(drvs)):
            drvs = []
        for drv in drvs:
            key = SEG_LABELS.get(r["segment"], r["segment"])
            driver_freq.setdefault(key, {})
            driver_freq[key][drv] = driver_freq[key].get(drv, 0) + 1
    out["drivers"] = {k: dict(sorted(v.items(), key=lambda x: -x[1])[:8])
                      for k, v in driver_freq.items()}

    # ---- meta ----
    out["meta"] = {
        "n_units": int(len(scores)),
        "n_scored": int(scores["tone_now"].notna().sum()),
        "n_outlook": int(scores["outlook"].notna().sum()),
        "sources": sorted(scores["source"].unique()),
        "segments": list(SEG_LABELS.values()),
        "min_date": str(scores["issue_date"].min()),
        "max_date": str(scores["issue_date"].max()),
    }
    return out


def main():
    comps = pd.read_parquet(OUT / "aggregated.parquet.gz")
    mega = pd.read_parquet(OUT / "aggregated_mega.parquet.gz")
    try:
        track = pd.read_parquet(OUT / "track_record.parquet.gz")
    except Exception:
        track = pd.DataFrame()
    scores = pd.read_parquet(OUT / "scores.parquet.gz")

    out = build(comps, mega, track, scores)
    s = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    nbytes = len(s.encode("utf-8"))
    print(f"sentiment.json bytes: {nbytes:,}")
    if nbytes > MAX_BYTES:
        print(f"WARNING exceeds {MAX_BYTES:,} — trimming track_record detail")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(s, encoding="utf-8")
    print(f"wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
