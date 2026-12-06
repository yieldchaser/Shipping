#!/usr/bin/env python3
"""3-month US Treasury bill rate (FRED series DTB3, secondary market, % a year).

Used as the cash-collateral yield of the freight ETFs (BDRY/BWET hold their
cash in T-bills / government money funds). FRED's graph CSV endpoint is public
and keyless; FRED data from the Federal Reserve Board is public domain.
Writes data/macro/tbill_3m.csv (date, rate_pct) from 2015 onward.
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "macro" / "tbill_3m.csv"
URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3"


def main() -> int:
    last = None
    for attempt in range(3):
        try:
            r = requests.get(URL, timeout=60, headers={"User-Agent": "curl/8.0"})
            r.raise_for_status()
            df = pd.read_csv(io.StringIO(r.text))
            break
        except Exception as e:  # noqa: BLE001
            last = e
    else:
        print(f"::warning::T-bill fetch failed: {last}")
        return 0
    df.columns = ["date", "rate_pct"]
    df["rate_pct"] = pd.to_numeric(df["rate_pct"], errors="coerce")
    df = df.dropna()
    df = df[df["date"] >= "2015-01-01"]
    if df.empty or not df["rate_pct"].between(-1, 25).all():
        print("::warning::T-bill series empty or out of range; file not written")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT, index=False, lineterminator="\n")
    print(f"T-bill 3m: {len(df)} rows, latest {df['date'].iloc[-1]} = {df['rate_pct'].iloc[-1]}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
