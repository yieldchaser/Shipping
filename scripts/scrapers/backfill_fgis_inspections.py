#!/usr/bin/env python3
"""
Backfill data/commodities/usda_ytd_grain_inspections_top20.csv from USDA FGIS raw
certificate files (https://fgisonline.ams.usda.gov/ExportGrainReport/CY{year}.csv).

Why: the agtransport Socrata dataset (5sxb-qe7q) only starts 2025-01-02 and itself has no
weeks between 2025-09-11 and 2025-12-31. FGIS raw files have every week.
Validated: FGIS aggregates reproduce Socrata monthly Gulf totals to 0.01 Mt and the
2026-09-10 week to 1 tonne per region.

Two jobs, because USDA restates certificates after the CSV is written:
  1. Append: weeks absent from the existing CSV are added from FGIS raw.
  2. Reconcile: a certificate that was restated by FGIS is now stored TWICE - once under
     the Socrata value (written by fetch_usda_fas_exports.py) and once under the FGIS
     value (written here). FGIS raw is the authoritative certificate list, so when the
     file already holds a live FGIS value for an identity, the non-live duplicate is
     dropped. Example: a 2026-09-10 CORN/MEXICO/GULF certificate FGIS restated from
     49500 t to 49499 t; the file kept both, double-counting the shipment. This job
     removes the 49500 duplicate and keeps 49499. It never deletes a Socrata-only row
     whose certificate is absent from live FGIS, so it does not bloat or churn the file.
"""
import io
import logging
import sys
import urllib.request
from datetime import datetime
from pathlib import Path
import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "commodities" / "usda_ytd_grain_inspections_top20.csv"
FGIS = "https://fgisonline.ams.usda.gov/ExportGrainReport/CY{y}.csv"
LB_PER_MT = 2204.62262


def load_year(y):
    logging.info("Downloading FGIS export grain report for CY%d...", y)
    raw = urllib.request.urlopen(urllib.request.Request(FGIS.format(y=y), headers={"User-Agent": "Mozilla/5.0"}), timeout=180).read()
    d = pd.read_csv(io.BytesIO(raw), low_memory=False, encoding="latin1")
    d.columns = [c.strip() for c in d.columns]
    return d


def to_repo_schema(f):
    date = pd.to_datetime(f["Thursday"].astype(str), format="%Y%m%d")
    cert = pd.to_datetime(f["Cert Date"].astype(str), format="%Y%m%d", errors="coerce")
    wk = date.dt.isocalendar().week.astype(int) - 1          # matches USDA 'week' numbering
    s = lambda c: f[c].astype(str).str.strip().replace({"nan": ""})
    out = pd.DataFrame({
        "date": date.dt.strftime("%Y-%m-%dT00:00:00.000"),
        "grain": s("Grain"),
        "class": s("Class"),
        "subclass": s("SubClass"),
        "destination": s("Destination"),
        "ams_reg": s("AMS Reg"),
        "mt": (pd.to_numeric(f["Pounds"], errors="coerce") / LB_PER_MT).round().astype("Int64"),
        "week": wk.where(wk > 0, 53),
        "month": cert.dt.month.fillna(date.dt.month).astype(int),
        "year": date.dt.year,
    })
    return out[out["mt"] > 0]


def _identity(r):
    """Certificate identity (week, grain, class, subclass, destination, region)."""
    s = lambda x: str(x).strip().upper() if pd.notna(x) else ""
    return (str(r["date"])[:10], s(r["grain"]), s(r["class"]), s(r["subclass"]),
            s(r["destination"]), s(r["ams_reg"]))


def main(years):
    if not OUT.exists():
        logging.error("Target file does not exist: %s", OUT)
        return
    cur = pd.read_csv(OUT)
    cur["_dt"] = pd.to_datetime(cur["date"]).dt.normalize()
    have = set(cur["_dt"])
    add, live_frames = [], []
    for y in years:
        try:
            f = to_repo_schema(load_year(y))
            fd = pd.to_datetime(f["date"]).dt.normalize()
            # weeks not in the file yet -> pure append
            miss = f[~fd.isin(have)]
            logging.info("[fgis] CY%d: %d missing weeks, %d rows to append", y, miss["date"].nunique(), len(miss))
            if not miss.empty:
                add.append(miss)
            live_frames.append(f)
        except Exception as e:
            logging.error("Failed loading FGIS CY%d: %s", y, e)

    # ---- Reconcile restated certificates ---------------------------------
    # A stored row is a superseded duplicate when:
    #   (a) its certificate identity exists in live FGIS, AND
    #   (b) its mt is NOT among the live FGIS mts for that identity, AND
    #   (c) the file already holds a live FGIS mt for that identity.
    # Then the stored row is the stale (Socrata) value of a cert FGIS restated;
    # dropping it keeps exactly the authoritative FGIS value, no double-count.
    if live_frames:
        live = pd.concat(live_frames, ignore_index=True)
        for c in ["grain", "class", "subclass", "destination", "ams_reg"]:
            live[c] = live[c].astype(str).str.strip().str.upper()
        live["_mt"] = live["mt"].astype("Int64")
        live_mts = {}
        for _, r in live.iterrows():
            live_mts.setdefault(_identity(r), set()).add(int(r["_mt"]))

        for c in ["grain", "class", "subclass", "destination", "ams_reg"]:
            cur[c] = cur[c].fillna("").astype(str).str.strip().str.upper()
        cur["_mt"] = pd.to_numeric(cur["mt"], errors="coerce").astype("Int64")

        stored_mts = {}
        for _, r in cur.iterrows():
            stored_mts.setdefault(_identity(r), set()).add(int(r["_mt"]))

        drop = []
        for i, r in cur.iterrows():
            k = _identity(r)
            if k not in live_mts:
                continue
            lmts = live_mts[k]
            if int(r["_mt"]) in lmts:
                continue
            # file must retain the authoritative live value for this identity
            if stored_mts.get(k, set()) & lmts:
                drop.append(i)
        if drop:
            cur = cur.drop(index=drop)
            logging.info("[fgis] reconcile: dropped %d restated duplicate rows", len(drop))
        else:
            logging.info("[fgis] reconcile: no restated duplicates to drop")

    if not add and drop:
        cur = cur.drop(columns=["_dt", "_mt"], errors="ignore")
        cur.to_csv(OUT, index=False, lineterminator="\n")
        logging.info("[fgis] reconcile-only: wrote %d total rows -> %s", len(cur), OUT)
        return
    if not add:
        logging.info("[fgis] No new weeks and no restatements; CSV is up to date.")
        return

    new = pd.concat([cur] + add, ignore_index=True).sort_values("date", ascending=False)
    new = new.drop(columns=["_dt", "_mt"], errors="ignore")
    new.to_csv(OUT, index=False, lineterminator="\n")
    logging.info("[fgis] wrote %d total rows -> %s", len(new), OUT)


if __name__ == "__main__":
    years = [int(a) for a in sys.argv[1:] if a.isdigit()]
    if not years:
        # Default to current and previous year
        now_y = datetime.now().year
        years = [now_y - 1, now_y]
    main(years)
