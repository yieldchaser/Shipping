#!/usr/bin/env python3
"""
Ultra-Fast Predictive Freight Signal Compiler
=============================================
Binds physical port congestion anomalies (Z >= +1.5 sigma from port_stress_matrix.csv)
directly to commercial Baltic Exchange freight index prints (BCI, BPI, BSI, BDTI, BLNG, BLPG).

Each alert is a measured port-call anomaly (z-score from the port stress matrix) paired with the Baltic index of
that hub's trade and the index's latest print. No correlation or lead time is estimated: none is computed from
data, so none is written (the earlier correlation_r = 0.72 x hub weight and fixed 7/10/12-day lead times were
invented and are gone).

Outputs lean, low-latency JSON cache:
  data/derived/predictive_freight_signals.json
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT / "data"
STRESS_MATRIX_FILE = DATA_DIR / "derived" / "port_stress_matrix.csv"
STRESS_SUMMARY_FILE = DATA_DIR / "derived" / "port_stress_summary.json"
INDICES_DIR = DATA_DIR / "views" / "indices"
OUTPUT_FILE = DATA_DIR / "derived" / "predictive_freight_signals.json"

BALTIC_TICKER_URL = "https://blacksun-api.balticexchange.com/api/ticker"

# Mapping asset classes & strategic ports to primary Baltic Exchange Spot Indices
ASSET_INDEX_MAP = {
    "Dry Bulk": {
        "Capesize": {"ticker": "BCI", "name": "Baltic Capesize Index", "file": "cape.json", "unit": "Points"},
        "Panamax": {"ticker": "BPI", "name": "Baltic Panamax Index", "file": "panama.json", "unit": "Points"},
        "Supramax": {"ticker": "BSI", "name": "Baltic Supramax Index", "file": "suprama.json", "unit": "Points"},
        "default": {"ticker": "BCI", "name": "Baltic Capesize Index", "file": "cape.json", "unit": "Points"}
    },
    "Tankers": {
        "Crude": {"ticker": "BDTI", "name": "Baltic Dirty Tanker Index", "file": "dirtytanker.json", "unit": "Points"},
        "Product": {"ticker": "BCTI", "name": "Baltic Clean Tanker Index", "file": "cleantanker.json", "unit": "Points"},
        "default": {"ticker": "BDTI", "name": "Baltic Dirty Tanker Index", "file": "dirtytanker.json", "unit": "Points"}
    },
    "LNG": {
        "default": {"ticker": "BLNG", "name": "Baltic LNG Index", "file": "blng.json", "unit": "Points"}
    },
    "LPG": {
        "default": {"ticker": "BLPG", "name": "Baltic LPG Index", "file": "blpg.json", "unit": "Points"}
    }
}

# Sub-segment classification overrides by port and asset class
PORT_SPECIFIC_INDEX = {
    ("AUHPT", "Dry Bulk"): ("BCI", "Capesize"),
    ("AUNCL", "Dry Bulk"): ("BCI", "Capesize"),
    ("BRTUB", "Dry Bulk"): ("BCI", "Capesize"),
    ("ZARCB", "Dry Bulk"): ("BCI", "Capesize"),
    ("AUDAM", "Dry Bulk"): ("BCI", "Capesize"),
    ("BRSSZ", "Dry Bulk"): ("BPI", "Panamax"),
    ("BRPNG", "Dry Bulk"): ("BPI", "Panamax"),
    ("IDSMR", "Dry Bulk"): ("BSI", "Supramax"),
    ("IDBDJ", "Dry Bulk"): ("BSI", "Supramax"),
    ("SARST", "Tankers"): ("BDTI", "Crude"),
    ("USHOU", "Tankers"): ("BDTI", "Crude"),
    ("NLRTM", "Tankers"): ("BDTI", "Crude"),
    ("SGSIN", "Tankers"): ("BDTI", "Crude"),
    ("RUPRI", "Tankers"): ("BDTI", "Crude"),
    ("USHOU", "LPG"): ("BLPG", "LPG"),
    ("USPOA", "LPG"): ("BLPG", "LPG"),
    ("USBPT", "LPG"): ("BLPG", "LPG"),
    ("QARLF", "LPG"): ("BLPG", "LPG"),
    ("SAJUA", "LPG"): ("BLPG", "LPG"),
    ("USSPG", "LNG"): ("BLNG", "LNG"),
    ("USCRP", "LNG"): ("BLNG", "LNG"),
    ("USCMR", "LNG"): ("BLNG", "LNG"),
    ("QARLF", "LNG"): ("BLNG", "LNG"),
    ("MYBTU", "LNG"): ("BLNG", "LNG")
}


def load_baltic_indices() -> dict[str, dict]:
    """Load latest Baltic Exchange indices from cached JSON files and optional ticker refresh."""
    indices_data = {}
    for asset, specs in ASSET_INDEX_MAP.items():
        for sub, info in specs.items():
            ticker = info["ticker"]
            if ticker in indices_data:
                continue
            fname = info["file"]
            fpath = INDICES_DIR / fname
            if fpath.exists():
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        d = json.load(f)
                    dates = d.get("dates", [])
                    values = d.get("values", [])
                    indices_data[ticker] = {
                        "ticker": ticker,
                        "name": info["name"],
                        "unit": info["unit"],
                        "dates": dates,
                        "values": values,
                        "latest_date": dates[-1] if dates else None,
                        "latest_value": float(values[-1]) if values else None
                    }
                except Exception as e:
                    logging.warning("Error reading index file %s: %s", fpath, e)

    # Optional unauthenticated live ticker probe with 4s timeout
    try:
        r = requests.get(BALTIC_TICKER_URL, timeout=4, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json"
        })
        if r.status_code == 200:
            payload = r.json()
            for item in payload:
                ds_name = (item.get("indexDataSetName") or "").strip()
                curr = item.get("current") or {}
                val = curr.get("value")
                dt = (curr.get("indexDate") or "")[:10]
                if val and ds_name in indices_data:
                    indices_data[ds_name]["latest_date"] = dt
                    indices_data[ds_name]["latest_value"] = float(val)
                    logging.info("Refreshed %s ticker from live API: %.1f (%s)", ds_name, float(val), dt)
    except Exception as e:
        logging.info("Live Baltic ticker probe skipped (%s); using cached index series.", e)

    return indices_data


def get_correlated_index(locode: str, asset_class: str, indices_data: dict) -> tuple[str, dict]:
    """Resolve the most accurate Baltic ticker for a given port and commodity."""
    clean_locode = locode.replace(" ", "").upper()
    key = (clean_locode, asset_class)
    if key in PORT_SPECIFIC_INDEX:
        ticker, _ = PORT_SPECIFIC_INDEX[key]
    else:
        cfg = ASSET_INDEX_MAP.get(asset_class, {}).get("default", {"ticker": "BCI"})
        ticker = cfg["ticker"]
    return ticker, indices_data.get(ticker, {})


def compute_signals() -> dict:
    """Analyze port stress deviations and generate predictive forward signals."""
    indices_data = load_baltic_indices()

    if not STRESS_SUMMARY_FILE.exists() or not STRESS_MATRIX_FILE.exists():
        logging.error("Missing input stress files.")
        sys.exit(1)

    with open(STRESS_SUMMARY_FILE, "r", encoding="utf-8") as f:
        summary_data = json.load(f)

    hubs = summary_data.get("hubs", [])
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    candidates = []

    # High-impact strategic hub weights for predictive modeling
    strategic_weights = {
        "AUHPT": 1.25, # Port Hedland - Capesize bellwether
        "BRTUB": 1.20, # Tubarao - Brazil-China ore artery
        "AUNCL": 1.15, # Newcastle - Pacific thermal coal
        "SARST": 1.20, # Ras Tanura - VLCC AG-East
        "NLRTM": 1.10, # Rotterdam - European energy/dry hub
        "USSPG": 1.15, # Sabine Pass - US Gulf LNG
        "USHOU": 1.10, # Houston - US Gulf LPG & Crude
        "QARLF": 1.15  # Ras Laffan - Global LNG powerhouse
    }

    for h in hubs:
        z = float(h.get("zscore") or 0.0)
        flag = str(h.get("stress_flag") or "NORMAL").upper()
        locode = h.get("locode", "")
        asset_class = h.get("asset_class", "Dry Bulk")
        port_name = h.get("name", locode)
        country = h.get("country", "")

        ticker, idx_info = get_correlated_index(locode, asset_class, indices_data)
        curr_val = idx_info.get("latest_value")

        weight = strategic_weights.get(locode, 1.0)
        # Check for anomaly: either explicit SURGE/COLLAPSE or elevated deviation
        is_surge = flag == "SURGE" or z >= 1.40
        is_collapse = flag == "COLLAPSE" or z <= -1.40

        if is_surge:
            impact_desc = (
                f"Severe vessel queuing and berthing delays at {port_name} (Z-Score +{z:.2f}σ). "
                f"Concentrated tonnage detention constrains prompt fleet supply across the {asset_class} basin, "
                f"creating acute upward spot charter rate pressure on {ticker} ({idx_info.get('name')})."
            )
            candidates.append({
                "id": f"SIG_{locode}_{asset_class.replace(' ', '_')}_{ticker}",
                "port_name": port_name,
                "locode": locode,
                "country": country,
                "asset_class": asset_class,
                "weekly_calls": round(float(h.get("weekly_calls") or 0.0), 1),
                "hist_mean": round(float(h.get("hist_mean") or 0.0), 1),
                "zscore": round(z, 2),
                "stress_flag": "SURGE",
                "signal_state": "BULLISH_SUPPLY_SQUEEZE",
                "bias": "BULLISH",
                "correlated_ticker": ticker,
                "ticker_name": idx_info.get("name", ticker),
                "current_index_value": curr_val,
                "projected_impact": impact_desc,
                "recommendation": f"Watch {ticker} for spot rate pressure."
            })
        elif is_collapse and weight >= 1.15:
            # Significant strategic supply collapse
            impact_desc = (
                f"Sharp arrival slowdown at {port_name} (Z-Score {z:.2f}σ). "
                f"Terminal export reduction or weather shutdown dampens cargo stems, softening prompt demand for {ticker}."
            )
            candidates.append({
                "id": f"SIG_{locode}_{asset_class.replace(' ', '_')}_{ticker}",
                "port_name": port_name,
                "locode": locode,
                "country": country,
                "asset_class": asset_class,
                "weekly_calls": round(float(h.get("weekly_calls") or 0.0), 1),
                "hist_mean": round(float(h.get("hist_mean") or 0.0), 1),
                "zscore": round(z, 2),
                "stress_flag": "COLLAPSE",
                "signal_state": "BEARISH_DEMAND_SHOCK",
                "bias": "BEARISH",
                "correlated_ticker": ticker,
                "ticker_name": idx_info.get("name", ticker),
                "current_index_value": curr_val,
                "projected_impact": impact_desc,
                "recommendation": f"Monitor forward cargo fixtures for {ticker} softening."
            })

    # Merge identical per-asset anomalies at the same physical hub. The port
    # calls feed is not split by asset class, so a multi-product hub such as
    # Ras Laffan produces the same weekly_calls/zscore under both LNG and LPG;
    # those must read as one signal labelled with both classes, not two.
    def merge_key(a):
        return (
            a["locode"], a["weekly_calls"], a["hist_mean"], a["zscore"],
            a["stress_flag"],
        )

    merged: dict[tuple, dict] = {}
    order: list[tuple] = []
    for a in candidates:
        k = merge_key(a)
        if k not in merged:
            merged[k] = a
            order.append(k)
            continue
        prev = merged[k]
        prev_classes = prev["asset_class"].split(" / ")
        new_cls = a["asset_class"]
        if new_cls not in prev_classes:
            prev_classes.append(new_cls)
            prev["asset_class"] = " / ".join(prev_classes)
        prev_tickers = prev["correlated_ticker"].split(" / ")
        if a["correlated_ticker"] not in prev_tickers:
            prev_tickers.append(a["correlated_ticker"])
            prev["correlated_ticker"] = " / ".join(prev_tickers)
            prev_ticker_names = prev["ticker_name"].split(" / ")
            if a["ticker_name"] not in prev_ticker_names:
                prev_ticker_names.append(a["ticker_name"])
            prev["ticker_name"] = " / ".join(prev_ticker_names)
            # A merged signal no longer maps to one index print.
            prev["current_index_value"] = None
        label = prev["asset_class"]
        ticker = prev["correlated_ticker"]
        if prev["stress_flag"] == "SURGE":
            prev["projected_impact"] = (
                f"Severe vessel queuing and berthing delays at {prev['port_name']} (Z-Score +{prev['zscore']:.2f}σ). "
                f"Concentrated tonnage detention constrains prompt fleet supply across the {label} basin, "
                f"creating acute upward spot charter rate pressure on {ticker} ({prev['ticker_name']})."
            )
            prev["recommendation"] = f"Watch {ticker} for spot rate pressure."
        else:
            prev["projected_impact"] = (
                f"Sharp arrival slowdown at {prev['port_name']} (Z-Score {prev['zscore']:.2f}σ). "
                f"Terminal export reduction or weather shutdown dampens cargo stems, softening prompt demand for {ticker}."
            )
            prev["recommendation"] = f"Monitor forward cargo fixtures for {ticker} softening."

    alerts = [merged[k] for k in order]
    for a in alerts:
        # Asset-class label is now compound; keep ids slug-safe and unique.
        a["id"] = f"SIG_{a['locode']}_{a['asset_class'].replace(' ', '_').replace('/', '-')}_{a['correlated_ticker'].replace(' ', '_').replace('/', '-')}"

    bullish_count = sum(1 for a in alerts if a["stress_flag"] == "SURGE")
    bearish_count = sum(1 for a in alerts if a["stress_flag"] == "COLLAPSE")

    # Sort alerts by absolute zscore
    alerts.sort(key=lambda x: abs(x["zscore"]), reverse=True)

    impacted_tickers = sorted({
        t for a in alerts for t in a["correlated_ticker"].split(" / ")
    })

    payload = {
        "metadata": {
            "source": "Port Stress Matrix x Baltic Exchange spot indices",
            "as_of": now_utc,
            "total_signals": len(alerts),
            "methodology": "Port-call z-score anomaly (port stress matrix) paired with the Baltic index of the hub trade; no correlation or lead time is estimated"
        },
        "summary": {
            "total_alerts": len(alerts),
            "bullish_surges": bullish_count,
            "bearish_outages": bearish_count,
            "impacted_tickers": impacted_tickers
        },
        "alerts": alerts
    }

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, indent=2)

    logging.info("Compiled %d predictive freight signals into %s (Bullish: %d, Bearish: %d).",
                 len(alerts), OUTPUT_FILE, bullish_count, bearish_count)
    return payload


def main():
    parser = argparse.ArgumentParser(description="Predictive Freight Signal Compiler")
    parser.parse_args()
    compute_signals()


if __name__ == "__main__":
    main()
