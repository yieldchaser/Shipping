#!/usr/bin/env python3
"""
scripts/acquire/backfill_major_miners_2026q3.py
================================================
One-shot backfill of the 2026 Q3 (Sep-2026 quarter) major-miner iron-ore
rows into data/commodities/major_miners_quarterly_shipments.csv.

Why: scripts/scrapers/fetch_major_miners_production.py builds the CSV purely
from its hardcoded OFFICIAL_FILINGS_REGISTRY, which ends at 2026 Q2. The Q3
filings exist and were verified live at the URLs below; this script appends
them so the Cargo tab's Major Miners panel is current.

All values were read from the cited official filings (no estimates):
  - Vale     : 10-29-2026 6-K (EDGAR 0001292814-26-005058)
               iron-ore production 88.4 Mt, sales 86.3 Mt (report text).
  - Rio Tinto: Q3 2026 operations review (EDGAR 0000863064-26-000041)
               Pilbara production 83,437 kt / Pilbara shipments 85,681 kt /
               global production 89,705 kt / global sales 90,770 kt.
  - BHP      : Operational review for the quarter ended 30 Sep 2026
               (EDGAR 0001193125-26-426886) — WAIO equity production
               64,299 kt, WAIO (100% basis) 71.9 Mt, equity sales 66,306 kt.
  - Fortescue: Sep-2026 Quarterly Production Report (ASX 03151489) —
               ore mined 62.7 Mt, processed 48.8 Mt, shipped 46.8 Mt
               (100%; FMG share 46.0 Mt), C1 US$21.98/wmt.

CAVEAT for the orchestrator: the weekly upstream_commodity_flows.yml workflow
re-runs fetch_major_miners_production.py, which rewrites the CSV from its
registry and will DROP these rows unless that registry is also updated (W5
scope) or this script is wired into the workflow after the fetcher.

Usage: python scripts/acquire/backfill_major_miners_2026q3.py
"""

from __future__ import annotations

import csv
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_FILE = REPO_ROOT / "data" / "commodities" / "major_miners_quarterly_shipments.csv"

CSV_COLUMNS = [
    "date", "quarter", "miner",
    "production_mt_100pct", "production_mt_equity_share",
    "shipments_mt_100pct", "shipments_mt_equity_share",
    "pilbara_production_mt", "pilbara_shipments_mt", "ore_mined_mt",
    "production_mt", "shipments_mt",
    "c1_cash_cost_usd_t", "annual_guidance", "primary_loading_terminals",
    "provenance", "exhibit_url", "table_row_label", "basis",
]

# 2026 Q3 rows, mirrored on the 2026 Q2 registry rows' column conventions.
Q3_ROWS = [
    {
        "date": "2026-09-30", "quarter": "2026 Q3", "miner": "Vale",
        "production_mt_100pct": 88.4, "production_mt_equity_share": "",
        "shipments_mt_100pct": 86.3, "shipments_mt_equity_share": "",
        "pilbara_production_mt": "", "pilbara_shipments_mt": "", "ore_mined_mt": "",
        "production_mt": 88.4, "shipments_mt": 86.3,
        "c1_cash_cost_usd_t": "", "annual_guidance": "",
        "primary_loading_terminals": "Ponta da Madeira, Tubarão",
        "provenance": "EDGAR:0001292814-26-005058",
        "exhibit_url": "https://www.sec.gov/Archives/edgar/data/917851/000129281426005058/vale20261029_6k.htm",
        "table_row_label": "Iron ore (production) / Iron ore (sales)",
        "basis": "Iron ore production (88.4 Mt) and sales (86.3 Mt); Vale official 6-K report",
    },
    {
        "date": "2026-09-30", "quarter": "2026 Q3", "miner": "Rio Tinto",
        "production_mt_100pct": "", "production_mt_equity_share": "",
        "shipments_mt_100pct": 90.770, "shipments_mt_equity_share": "",
        "pilbara_production_mt": 83.437, "pilbara_shipments_mt": 85.681, "ore_mined_mt": "",
        "production_mt": 83.437, "shipments_mt": 90.770,
        "c1_cash_cost_usd_t": "", "annual_guidance": "",
        "primary_loading_terminals": "Dampier, Cape Lambert",
        "provenance": "EDGAR:0000863064-26-000041",
        "exhibit_url": "https://www.sec.gov/Archives/edgar/data/863064/000086306426000041/ex1prodresults.htm",
        "table_row_label": "Global iron ore sales / Total shipments ('000 tonnes) / Total production ('000 tonnes)",
        "basis": "Pilbara operations 100% basis ('000 tonnes); Rio Tinto official 6-K report",
    },
    {
        "date": "2026-09-30", "quarter": "2026 Q3", "miner": "BHP",
        "production_mt_100pct": 71.9, "production_mt_equity_share": 64.299,
        "shipments_mt_100pct": "", "shipments_mt_equity_share": 66.306,
        "pilbara_production_mt": "", "pilbara_shipments_mt": "", "ore_mined_mt": "",
        "production_mt": 71.9, "shipments_mt": "",
        "c1_cash_cost_usd_t": "", "annual_guidance": "",
        "primary_loading_terminals": "Port Hedland (Nelson Point, Finucane)",
        "provenance": "EDGAR:0001193125-26-426886",
        "exhibit_url": "https://www.sec.gov/Archives/edgar/data/811809/000119312526426886/d293555d6k.htm",
        "table_row_label": "WAIO (100% basis) (Mt) / Western Australia Iron Ore (WAIO)",
        "basis": "WAIO 100% basis production (71.9 Mt) & BHP equity share Sep 2026 production (64,299 kt) and sales (66,306 kt); BHP Operational Review",
    },
    {
        "date": "2026-09-30", "quarter": "2026 Q3", "miner": "Fortescue",
        "production_mt_100pct": 48.8, "production_mt_equity_share": "",
        "shipments_mt_100pct": 46.8, "shipments_mt_equity_share": 46.0,
        "pilbara_production_mt": "", "pilbara_shipments_mt": "", "ore_mined_mt": 62.7,
        "production_mt": 48.8, "shipments_mt": 46.8,
        "c1_cash_cost_usd_t": 21.98, "annual_guidance": "",
        "primary_loading_terminals": "Port Hedland (Herb Elliott)",
        "provenance": "ASX:03151489",
        "exhibit_url": "https://cdn-api.markitdigital.com/apiman-gateway/ASX/asx-research/1.0/file/2924-03151489",
        "table_row_label": "Total ore shipped / Total ore processed / Total ore mined / Hematite C1 unit cost",
        "basis": "Ore mined 62.7 Mt; Total ore processed 48.8 Mt; Total ore shipped 100% basis (46.8 Mt) and Fortescue equity share (46.0 Mt); Hematite C1 US$21.98/wmt",
    },
]


def _key(row) -> tuple:
    return (row["date"], row["quarter"], row["miner"])


def main() -> None:
    rows = []
    with open(OUT_FILE, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        rows = [dict(r) for r in reader]

    existing = {_key(r) for r in rows}
    added = 0
    for q3 in Q3_ROWS:
        if _key(q3) in existing:
            print(f"skip (already present): {q3['miner']} {q3['quarter']}")
            continue
        rows.append({c: q3.get(c, "") for c in CSV_COLUMNS})
        added += 1

    rows.sort(key=lambda r: (r["date"], r["miner"]))

    with open(OUT_FILE, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    print(f"appended {added} rows -> {OUT_FILE} ({len(rows)} rows total)")
    for r in rows:
        if r["quarter"] == "2026 Q3":
            print(f"  {r['miner']:<10} prod100pct={r['production_mt_100pct']!r:<6} "
                  f"ship100pct={r['shipments_mt_100pct']!r:<8} "
                  f"eq={r['shipments_mt_equity_share']!r:<6} "
                  f"pilbarap={r['pilbara_production_mt']!r:<8} pilbaras={r['pilbara_shipments_mt']!r:<8}")


if __name__ == "__main__":
    main()
