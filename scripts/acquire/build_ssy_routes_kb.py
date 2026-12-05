#!/usr/bin/env python3
"""
scripts/acquire/build_ssy_routes_kb.py
=======================================
Build data/kb_site/ssy_routes.json for the site UI: per SSY Capesize route the
weekly $/t history (full), latest value, w/w and 4-week change, plus the
Atlantic/Pacific SSY index history, and the Fearnleys/Baltic route equivalents
where the same route exists (C3 Tubarao-Qingdao, C5 W.Australia-Qingdao, etc.).

Sources (read-only, no network):
- data/extracted/series/ssy_route_rates_series.csv
- data/extracted/series/ssy_capesize_index_time_series.csv
- data/extracted/series/ssy_capesize_index_series.csv
- data/derived/fearnleys_dry_routes_daily.json   (Fearnleys daily assessments)
- data/views/routes/C3.json, C5.json             (Baltic route views)

Output: data/kb_site/ssy_routes.json
"""

from __future__ import annotations

import csv
import json
import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SERIES_DIR = REPO_ROOT / "data" / "extracted" / "series"
DERIVED_DIR = REPO_ROOT / "data" / "derived"
VIEWS_ROUTES = REPO_ROOT / "data" / "views" / "routes"
OUT_DIR = REPO_ROOT / "data" / "kb_site"


def _f(x) -> float | None:
    """Parse a CSV cell to float, tolerating empties / '-'. Never fabricate."""
    if x is None:
        return None
    s = str(x).strip().replace(",", "")
    if s in ("", "-", "N/A", "nan", "None", "null"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _load_route_rates():
    """Return {basin: {route: {date: {rate_prev, rate_curr, change}}}} sorted by date."""
    out = {}
    with open(SERIES_DIR / "ssy_route_rates_series.csv", newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            basin = r["basin"]
            route = r["route"]
            d = r["issue_date"]
            out.setdefault(basin, {}).setdefault(route, {})[d] = {
                "rate_prev": _f(r["rate_prev"]),
                "rate_curr": _f(r["rate_curr"]),
                "change_usd_t": _f(r["change_usd_t"]),
                "cargo_size": r["cargo_size"],
                "weight_pct": r["weight_pct"],
                "rates_date_prev": r["rates_date_prev"],
                "rates_date_curr": r["rates_date_curr"],
            }
    return out


def _load_index_ts():
    """Return {basin: {date: {index_prev, index_curr, change_prev, change_4w, change_1y, change_2y}}}."""
    out = {}
    with open(SERIES_DIR / "ssy_capesize_index_time_series.csv", newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            basin = r["basin"]
            d = r["issue_date"]
            out.setdefault(basin, {})[d] = {
                "calculated_index_prev": _f(r["calculated_index_prev"]),
                "calculated_index_curr": _f(r["calculated_index_curr"]),
                "change_prev_index": _f(r["change_prev_index"]),
                "change_4w": _f(r["change_4w"]),
                "change_1y": _f(r["change_1y"]),
                "change_2y": _f(r["change_2y"]),
                "rates_date_prev": r["rates_date_prev"],
                "rates_date_curr": r["rates_date_curr"],
            }
    return out


def _load_index_chart():
    """Return {route: [[date, value], ...]} from the chart-index series (weekly composite).

    Prefer the printed index (the number SSY actually printed in the report, which
    is the report-week index as read off the PDF) over the chart value (an aggregate
    re-computed from the week's n_reports). The two differ slightly (e.g. Pacific
    2026-11-27: printed 11011.0, value 11004.1).
    """
    out = {}
    with open(SERIES_DIR / "ssy_capesize_index_series.csv", newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rt = r["route"]
            v = _f(r["printed_index"])
            if v is None:
                v = _f(r["value"])
            if v is not None:
                out.setdefault(rt, []).append([r["date"], v])
    return out


def _load_fearnleys_daily():
    """Return {series_key: {"label","route","unit","tsid","pts":[[ms,val],...]}}."""
    d = json.loads((DERIVED_DIR / "fearnleys_dry_routes_daily.json").read_text(encoding="utf-8"))
    return d.get("series", {})


def _baltic_card(cid: str):
    """Rebuild [[date_iso, value], ...] for a Baltic route view card."""
    d = json.loads((VIEWS_ROUTES / f"{cid}.json").read_text(encoding="utf-8"))
    h = d["header"]
    first = datetime.date.fromisoformat(h["first"])
    pts = []
    for off, v in zip(d["day_offsets"], d["values"]):
        pts.append([(first + datetime.timedelta(days=int(off))).isoformat(), v])
    return pts


def _build_route_block(basin, route, pts_map, fearnleys, baltic_c3, baltic_c5):
    """Build one route's JSON block with full history + latest + w/w + 4w change + equivalents."""
    hist = []
    dates = sorted(pts_map.keys())
    for d in dates:
        r = pts_map[d]
        hist.append({
            "date": d,
            "rate_prev": r["rate_prev"],
            "rate_curr": r["rate_curr"],
            "change_usd_t": r["change_usd_t"],
        })
    latest_date = dates[-1] if dates else None
    latest = pts_map.get(latest_date) if latest_date else None
    latest_val = latest["rate_curr"] if latest else None

    # w/w: current issue rate_curr vs prev issue rate_curr (rate_curr of week-ago issue)
    prev_date = dates[-2] if len(dates) >= 2 else None
    ww_change = None
    if prev_date and latest_val is not None:
        prev_curr = pts_map[prev_date]["rate_curr"]
        if prev_curr is not None:
            ww_change = round(latest_val - prev_curr, 2)

    # 4-week change: current rate_curr vs rate_curr 4 issues ago
    idx4 = dates[-5] if len(dates) >= 5 else None
    chg_4w = None
    if idx4 and latest_val is not None:
        v4 = pts_map[idx4]["rate_curr"]
        if v4 is not None:
            chg_4w = round(latest_val - v4, 2)

    # equivalents: map SSY route -> Fearnleys series keys
    # SSY Atlantic TUBARAO/QINGDAO == Fearnleys CAPESIZE_TUBARAO_QINGDAO (tsid 10001) == Baltic C3
    # SSY Pacific DAMPIER/QINGDAO  == Fearnleys CAPESIZE_AUSTRALIA_CHINA (tsid 10002) == Baltic C5
    route_key = f"{basin}::{route}".upper()
    eq = []
    if route_key == "ATLANTIC::TUBARAO/QINGDAO":
        if "CAPESIZE_TUBARAO_QINGDAO" in fearnleys:
            f = fearnleys["CAPESIZE_TUBARAO_QINGDAO"]
            eq.append({"broker": "fearnleys", "route": f["label"], "unit": f.get("unit", "usd/tonne"),
                       "tsid": f["tsid"], "pts": f["pts"]})
        eq.append({"broker": "baltic", "route": "C3 Tubarao to Qingdao", "unit": "usd/tonne",
                   "pts": baltic_c3})
    elif route_key == "PACIFIC::DAMPIER/QINGDAO":
        if "CAPESIZE_AUSTRALIA_CHINA" in fearnleys:
            f = fearnleys["CAPESIZE_AUSTRALIA_CHINA"]
            eq.append({"broker": "fearnleys", "route": f["label"], "unit": f.get("unit", "usd/tonne"),
                       "tsid": f["tsid"], "pts": f["pts"]})
        eq.append({"broker": "baltic", "route": "C5 West Australia to Qingdao", "unit": "usd/tonne",
                   "pts": baltic_c5})
    elif route_key in ("PACIFIC::NSW/ZHOUSHAN", "PACIFIC::RICHARDS BAY/MUNDRA"):
        # Fearnleys CAPESIZE_NEWCASTLE_QINGDAO covers Newcastle -> Qingdao (NSW coal)
        if "CAPESIZE_NEWCASTLE_QINGDAO" in fearnleys:
            f = fearnleys["CAPESIZE_NEWCASTLE_QINGDAO"]
            eq.append({"broker": "fearnleys", "route": f["label"], "unit": f.get("unit", "usd/tonne"),
                       "tsid": f["tsid"], "pts": f["pts"]})

    return {
        "basin": basin,
        "route": route,
        "unit": "usd/tonne",
        "cargo_size": latest["cargo_size"] if latest else None,
        "weight_pct": latest["weight_pct"] if latest else None,
        "rates_date_prev": latest["rates_date_prev"] if latest else None,
        "rates_date_curr": latest["rates_date_curr"] if latest else None,
        "latest_date": latest_date,
        "latest_value": latest_val,
        "change_ww": ww_change,
        "change_4w": chg_4w,
        "history": hist,
        "equivalents": eq,
    }


def main() -> None:
    route_rates = _load_route_rates()
    index_ts = _load_index_ts()
    index_chart = _load_index_chart()
    fearnleys = _load_fearnleys_daily()
    baltic_c3 = _baltic_card("C3")
    baltic_c5 = _baltic_card("C5")

    routes = []
    for basin in ("Atlantic", "Pacific"):
        for route in sorted(route_rates.get(basin, {}).keys()):
            routes.append(_build_route_block(basin, route, route_rates[basin][route],
                                             fearnleys, baltic_c3, baltic_c5))

    indices = []
    for basin in ("Atlantic", "Pacific"):
        pts = index_ts.get(basin, {})
        dates = sorted(pts.keys())
        hist = []
        for d in dates:
            r = pts[d]
            hist.append({
                "date": d,
                "index_prev": r["calculated_index_prev"],
                "index_curr": r["calculated_index_curr"],
                "change_prev": r["change_prev_index"],
                "change_4w": r["change_4w"],
                "change_1y": r["change_1y"],
                "change_2y": r["change_2y"],
            })
        last = pts[dates[-1]] if dates else {}
        indices.append({
            "basin": basin,
            "latest_date": dates[-1] if dates else None,
            "latest_index": last.get("calculated_index_curr"),
            "change_prev": last.get("change_prev_index"),
            "change_4w": last.get("change_4w"),
            "change_1y": last.get("change_1y"),
            "change_2y": last.get("change_2y"),
            "history": hist,
            "chart": index_chart.get(basin.upper(), []),
        })

    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    payload = {
        "meta": {
            "series_id": "ssy_routes",
            "source": "SSY Capesize Index weekly reports via Hellenic Shipping News",
            "unit_notes": "route tables are $/t (weekly issue vs prior issue). T/C rows in the route "
                          "table are $/t-equivalents of the trip (see SSY PDF); the separate $/day "
                          "Timecharter table is in ssy_capesize_index_time_series.csv as tc_trip/tc_round.",
            "built_utc": now,
            "route_count": len(routes),
            "index_count": len(indices),
        },
        "routes": routes,
        "indices": indices,
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "ssy_routes.json"
    out.write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size} bytes, {len(routes)} routes, {len(indices)} indices)")


if __name__ == "__main__":
    main()
