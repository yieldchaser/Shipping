"""Broker series export: recurring broker series from the extracted series CSVs.

Source: data/extracted/series/*_series.csv (the same files the ingest pipeline
writes; fresher than the observation table for publishers like Clarksons whose
DB import is stale). Grouped publisher -> series.

For each series:
    name, unit, frequency (weekly unless the file cadence shows otherwise),
    last value + date, a 3-year history thinned to weekly, and staleness vs the
    publisher's cadence (reusing the series_freshness SOURCES rules).

Value-column selection (fail-closed):
  - VALUE_SPECS names, per series file, the one documented value column, the
    dimension columns that identify one series inside the file (route, index_name,
    ...) and optionally the date column. One (value, key) combination is exported
    per file: the key with the most observations among those present on the
    newest date, so a series never mixes routes/indices.
  - files without a spec fall back to a column literally named one of
    FALLBACK_VALUE_COLS (value, close, rate, index_current, price, ...).
  - a column that looks like a date/year/week/issue/page/id (NON_VALUE_COL) is
    never used as a value; a file with no defensible value column is dropped
    (record-level deal lists and commentary files are not series and are dropped).
  - unit: a unit/units column on the newest row, else the value column name
    (e.g. price_usd_per_ldt -> USD/LDT). label: the value column plus the key
    values; never free row text.

History is thinned to weekly (the newest value per ISO week, up to 156 weeks).
Staleness = days between the build date and the newest row; status is
fresh / lagging / stale / discontinued against the series cadence (see _status).

Output: data/kb_site/broker_series.json  (index)
        data/kb_site/broker_series/<publisher>.json
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.site_export import OUT, connect, kb_through, meta_block, validate_against, write_json

SERIES_DIR = ROOT / "data/extracted/series"
MD_DIR = ROOT / "data/extracted/md"

DATE_COLS = ("issue_date", "report_date", "published_date", "date", "as_of_date", "week_ending")

# never a value column: dates, years, weeks, issue/page/id counters, ranks
NON_VALUE_COL = re.compile(
    r"^(.*_)?(date|id)$|^(year|yob|week|month|issue|page|rank|period|day_offset|item_no|built)(_|$)|"
    r"_(year|week|month)$|^(report|through|last)_(year|week|weeks)$", re.I)

FALLBACK_VALUE_COLS = ("value", "close", "rate", "index_current", "composite_index", "price",
                       "rate_current", "price_current", "current_value", "value_current")

# family -> (value column, key columns, date column or None for the default)
VALUE_SPECS: dict[str, tuple[str, tuple[str, ...], str | None]] = {
    "advanced_shipping_demolition": ("price_usd_per_ldt", ("segment", "country"), None),
    "advanced_shipping_secondhand_matrix": ("current_price_usd_mill", ("sector", "vessel_class", "size_str", "age"), None),
    "affinity_bda": ("price_usd_per_ldt", ("segment",), None),
    "affinity_indices": ("value", ("index_name",), None),
    "affinity_tce": ("tce_usd_per_day", ("sector", "route"), None),
    "athenian_historical_demolition_prices": ("price_usd_per_ldt", ("sector",), None),
    "athenian_indicative_demolition": ("price_usd_per_ldt", ("vessel_type", "country"), None),
    "baltic_ncfi": ("index_current", ("route",), None),
    "bancosta_commodities": ("price_current", ("category", "item"), None),
    "bancosta_demolition": ("price_current", ("record_type", "segment_location"), None),
    "bancosta_ffa": ("rate_current", ("vessel_class", "tenor"), None),
    "bancosta_freight_rates": ("rate_current", ("sector", "route_or_benchmark"), None),
    "bancosta_fx": ("rate_current", ("currency_pair",), None),
    "bancosta_newbuilding": ("price_current", ("record_type", "vessel_type"), None),
    "bancosta_secondhand_matrix": ("price_current_usd_m", ("vessel_type",), None),
    "bancosta_vhss": ("value_current", ("segment",), None),
    "best_oasis_demolition": ("bulker_usd_ldt", ("location",), None),
    "best_oasis_exchange_rates": ("brent_crude_usd", (), None),
    "breakwave_fundamentals": ("ytd_value", ("sector", "category", "metric"), None),
    "carriers_bda": ("price_usd_per_ldt", ("segment", "place"), None),
    "carriers_bspa": ("price_usd_m", ("sector", "vessel_class", "size_dwt"), None),
    "carriers_dry_tc_period": ("rate_usd_day", ("vessel_class", "tenor"), None),
    "carriers_dry_weighted_routes": ("current_rate_usd_day", ("route_vessel_class",), None),
    "carriers_indices": ("current_value", ("index_name",), None),
    "carriers_tanker_tce": ("current_value", ("metric_name",), None),
    "clarksons_macro": ("bdi", (), None),
    "drewry_ais_crude_aframax": ("current_utilisation_pct", (), "published_date"),
    "drewry_ais_crude_suezmax": ("current_utilisation_pct", (), "published_date"),
    "drewry_ais_crude_vlcc": ("current_utilisation_pct", (), "published_date"),
    "drewry_ais_drybulk_capesize": ("current_utilisation_pct", (), "published_date"),
    "drewry_ais_drybulk_handysize": ("current_utilisation_pct", (), "published_date"),
    "drewry_ais_drybulk_panamax": ("current_utilisation_pct", (), "published_date"),
    "drewry_ais_drybulk_supramax": ("current_utilisation_pct", (), "published_date"),
    "drewry_ais_lpg_fr": ("current_utilisation_pct", (), "published_date"),
    "drewry_ais_product_lr1": ("current_utilisation_pct", (), "published_date"),
    "drewry_ais_product_lr2": ("current_utilisation_pct", (), "published_date"),
    "drewry_wci": ("composite_index", (), None),
    "fearnleys_drybulk_growth": ("value_pct", ("segment", "metric"), None),
    "gibson_bunker_prices": ("price_current", ("port", "grade"), None),
    "gibson_tanker_spot": ("rate_current", ("route_code", "vessel_class"), None),
    "gms_demolition_rankings": ("dry_bulk_usd_ldt", ("location",), None),
    "hellenic_alibra_dry_tc": ("rate_usd_pdpr", ("vessel_class", "tenor", "basin"), None),
    "hellenic_alibra_tanker_tc": ("rate_usd_pdpr", ("vessel_class", "tenor"), None),
    "hellenic_best_oasis_demolition": ("bulker_usd_ldt", ("location",), None),
    "hellenic_capesize_c3_c5": ("c3_tubarao_qingdao_usd_t", (), None),
    "hellenic_gms_demolition": ("dry_bulk_usd_ldt", ("location",), None),
    "hellenic_iron_ore_daily": ("iosi_bench_usd_dmt", (), None),
    "hellenic_iron_ore_pdf_averages": ("mtd", ("index_name", "market_type", "fe_content"), None),
    "hellenic_iron_ore_pdf_brands": ("price", ("brand", "market_type"), None),
    "hellenic_iron_ore_pdf_dashboard": ("value", ("indicator", "contract"), None),
    "hellenic_iron_ore_pdf_domestic_concentrate": ("price_usd_t", ("province", "region", "product", "basis"), None),
    "hellenic_iron_ore_pdf_freight_rates": ("c5_waust_usd_t", (), None),
    "hellenic_iron_ore_pdf_futures": ("price", ("exchange", "contract"), None),
    "hellenic_iron_ore_pdf_import_volumes": ("volume_mt", ("period",), None),
    "hellenic_iron_ore_pdf_index_comparisons": ("iosi62_usd_dmt", (), None),
    "hellenic_iron_ore_pdf_indices": ("price", ("index_name", "market", "fe_content"), None),
    "hellenic_iron_ore_pdf_normalisations": ("value", ("market_type", "element", "applicable_range"), None),
    "hellenic_iron_ore_pdf_port_differentials": ("differential_rmb_wmt", ("port",), None),
    "hellenic_iron_ore_pdf_port_inventories": ("inventory_mt", ("terminal",), None),
    "hellenic_iron_ore_pdf_spreads": ("spread_to_benchmark", ("index_name", "fe_content", "market_type", "benchmark_index"), None),
    "hellenic_iron_ore_pdf_steel_mill_pnl": ("price_or_margin", ("category",), None),
    "hellenic_iron_ore_pdf_steel": ("price_rmb_t", ("product",), None),
    "hellenic_iron_ore_table": ("cfr_usd_dmt", ("index_family", "index_code", "fe_grade"), None),
    "hellenic_smm_market_drivers": ("port_inventory_35_ports_mt_million", (), None),
    "intermodal_baltic_indices": ("index_current", ("index_name",), None),
    "intermodal_bunkers": ("price_usd_per_mt", ("fuel_grade", "port"), None),
    "intermodal_currencies": ("rate_current", ("market_currency",), None),
    "intermodal_demolition_prices": ("price_current_usd_per_ldt", ("sector", "country"), None),
    "intermodal_demolition": ("price_current_usd_per_ldt", ("record_type", "sector", "country"), None),
    "intermodal_indicative_values": ("price_usd_m_current", ("sector", "vessel_class", "age_profile"), None),
    "intermodal_macro_daily": ("value", ("category", "indicator"), "print_date"),
    "intermodal_macro": ("latest_value", ("category", "indicator"), None),
    "intermodal_maritime_stocks": ("current_price", ("company",), None),
    "intermodal_newbuilding_prices": ("price_current_usd_m", ("sector", "vessel_type", "size"), None),
    "intermodal_newbuilding": ("price_current_usd_m", ("record_type", "sector", "vessel_type", "size"), None),
    "intermodal_tanker_spot": ("tce_usd_day_current", ("vessel_class", "route"), None),
    "intermodal_tc_rates": ("rate_usd_day_current", ("sector", "vessel_class", "tenor"), None),
    "ism_coaster_freight": ("value", ("segment", "route_title", "series_name"), None),
    "ism_handy_freight": ("value", ("segment", "route_title", "series_name"), None),
    "lion_demolition": ("price_point", ("country", "vessel_type"), None),
    "lion_demometer": ("price_point", ("country", "vessel_type"), None),
    "poten_fixtures": ("fixtures_count", ("cargo_type", "vessel_size"), None),
    "poten_fleet_statistics": ("fleet_count", ("vessel_class",), None),
    "poten_tanker_orderbook_age": ("orderbook_pct", ("segment",), None),
    "seabrokers_feature_vessels": ("value", ("vessel_class", "metric"), None),
    "seabrokers_osv_monthly_history": ("value", ("vessel_class", "metric"), None),
    "seabrokers_osv_spot_rates": ("value", ("vessel_class", "metric"), None),
    "seabrokers_osv_utilisation": ("value", ("vessel_class", "metric"), None),
    "seabrokers_renewables_and_ets": ("value", ("section", "metric"), None),
    "seabrokers_rig_utilisation_monthly": ("value", ("region", "metric"), None),
    "seabrokers_rigs_market": ("value", ("section", "region", "vessel_class", "metric"), None),
    "seabrokers_snp_auctions": ("value", ("vessel_class", "metric"), None),
    "signal_vessel_counts": ("count", ("sector", "vessel_class", "metric", "region"), None),
    "ssy_capesize_index": ("value", ("route", "basis"), None),
    "ssy_capesize_index_time": ("calculated_index_curr", ("basin",), None),
    "ssy_route_rates": ("rate_curr", ("basin", "route", "cargo_size"), None),
    "star_asia_bunker": ("price_usd_t", ("port", "grade"), None),
    "star_asia_demolition": ("price_usd_per_ldt", ("destination", "segment"), None),
    "star_asia_ferrous_scrap": ("usd_high", ("country", "origin", "grade"), None),
    "star_asia_fx": ("rate", ("currency_pair",), None),
    "star_asia_iron_ore": ("price_usd_mt", ("commodity", "grade_origin"), None),
    "star_asia_ldt_comparison": ("ldt_tonnage", ("location", "year"), None),
    "star_asia_metals_energy": ("price", ("category", "index_name", "contract"), None),
    "star_asia_tc_rates": ("rate_usd_day", ("sector", "vessel_type", "dwt"), None),
    "star_asia_valuation_matrix": ("five_year_usd_m", ("sector", "vessel_type", "size_dwt_teu"), None),
    "xclusiv_baltic_indices": ("index_value", ("sector", "index_name"), None),
    "xclusiv_demolition": ("price_usd_per_ldt", ("segment", "country"), None),
    "xclusiv_freight_benchmarks": ("rate_usd_day", ("sector", "vessel_class", "metric"), None),
    "xclusiv_macro_bunkers": ("vlsfo_usd_mt", ("port",), None),
    "xclusiv_newbuilding_prices": ("price_usd_mill", ("sector", "vessel_type"), None),
    "xclusiv_secondhand": ("price_usd_mill", ("sector", "vessel_type", "tenor"), None),
}

UNIT_FROM_COL = (  # (regex on value column name, unit)
    (re.compile(r"ldt|lt$"), "USD/LDT"),
    (re.compile(r"pdpr"), "USD/day (pdpr)"),
    (re.compile(r"usd_(per_)?day|usd_day|tce_usd|rate_usd_day"), "USD/day"),
    (re.compile(r"usd_(m|mill)\b|usd_m_|_usd_m$|usd_mill"), "USD m"),
    (re.compile(r"rmb_(w?m?t)$|rmb_wmt|rmb_t"), "RMB/t"),
    (re.compile(r"usd_(per_)?(mt|t|dmt)$|usd_dmt|usd_mt|usd_t$"), "USD/t"),
    (re.compile(r"_pct$|pct_|utilisation"), "%"),
    (re.compile(r"_mt$|mt_million"), "Mt"),
)

CADENCE = {  # publisher prefix -> expected cadence in days (series_freshness SOURCES)
    "star_asia": 6, "bancosta": 10, "affinity": 7, "clarksons": 10, "xclusiv": 6,
    "best_oasis": 7, "gms": 7, "carriers": 7, "lion": 7, "advanced_shipping": 6,
    "seabrokers": 31, "athenian": 14, "poten": 7, "breakwave": 3, "gibson": 7,
    "drewry": 7, "intermodal": 7, "hellenic": 7, "fearnleys": 7, "ssy": 7,
    "ism": 7, "agora": 7, "singletons": 7,
}

PUBLISHER_NAMES = {
    "star_asia": "Star Asia", "bancosta": "Banchero Costa", "affinity": "Affinity",
    "clarksons": "Clarksons", "xclusiv": "Xclusiv", "best_oasis": "Best Oasis",
    "gms": "GMS", "carriers": "Carriers", "lion": "Lion",
    "advanced_shipping": "Advanced Shipping", "seabrokers": "Seabrokers",
    "athenian": "Athenian", "poten": "Poten", "breakwave": "Breakwave",
    "gibson": "Gibson", "drewry": "Drewry", "intermodal": "Intermodal",
    "hellenic": "Hellenic", "fearnleys": "Fearnleys", "ssy": "SSY",
    "ism": "ISM", "agora": "Agora", "singletons": "Singletons",
}


def _series_family(name: str) -> str:
    return name.split("_series")[0]


def _md_newest(pub_folder: str) -> str | None:
    d = MD_DIR / pub_folder
    if not d.is_dir():
        return None
    best = None
    name_re = re.compile(r"(20\d\d)-(\d\d)-(\d\d)|_(\d\d)_(\d\d)_(20\d\d)_|(20\d\d)_W(\d\d)")
    for p in d.rglob("*.md"):
        m = name_re.search(p.name)
        if m:
            g = m.groups()
            cand = None
            if g[0]:
                cand = f"{g[0]}-{g[1]}-{g[2]}"
            elif g[3]:
                cand = f"{g[5]}-{g[4]}-{g[3]}"
            else:
                try:
                    cand = dt.date.fromisocalendar(int(g[6]), int(g[7]), 1).isoformat()
                except ValueError:
                    cand = None
            if cand and (best is None or cand > best):
                best = cand
    return best


def _read_csv(path: Path) -> tuple[list[str], list[list]]:
    csv.field_size_limit(10 ** 9)
    with open(path, encoding="utf-8-sig", errors="ignore", newline="") as fh:
        rd = csv.reader(fh)
        hdr = next(rd, None)
        if not hdr:
            return [], []
        rows = [r for r in rd if any(c.strip() for c in r)]
    return [h.strip() for h in hdr], rows


_NUM = re.compile(r"^([+-]?\d[\d,]*\.?\d*|[+-]?\.\d+)\s*(?:%|/\s*[A-Za-z]+)?$")


def _num(s: str) -> float | None:
    """Parse a printed number; tolerates thousands commas, a trailing % or '/ LDT'."""
    m = _NUM.match((s or "").strip())
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _thin_to_weekly(rows: list[tuple[str, float]], max_weeks: int = 156) -> list[dict]:
    """Newest value per ISO week, up to max_weeks weeks."""
    by_week: dict[str, tuple[str, float]] = {}
    for date_s, val in rows:
        iso = dt.date.fromisoformat(date_s).isocalendar()
        wk = f"{iso[0]}-W{iso[1]:02d}"
        # keep newest date per week
        if wk not in by_week or date_s > by_week[wk][0]:
            by_week[wk] = (date_s, val)
    weeks = sorted(by_week, reverse=True)[:max_weeks]
    return [{"week": wk, "date": by_week[wk][0], "value": by_week[wk][1]} for wk in weeks]


def _publisher_prefix(stem: str) -> str:
    """Longest PUBLISHER_NAMES key that prefixes the file stem (star_asia_fx -> star_asia)."""
    hits = [k for k in PUBLISHER_NAMES if stem == k or stem.startswith(k + "_")]
    return max(hits, key=len) if hits else stem.split("_")[0]


def _is_non_value_col(name: str) -> bool:
    return bool(NON_VALUE_COL.search(name.strip()))


def _pick_columns(family: str, hdr: list[str]) -> dict | None:
    """Resolve {value, keys, date} column names for a series file, or None.

    Returns None (series dropped) when no defensible value column exists.
    """
    lower = {h.lower(): h for h in hdr}
    date_col = None
    spec = VALUE_SPECS.get(family)
    if spec:
        value, keys, date_override = spec
        value_col = lower.get(value.lower())
        if value_col is None or _is_non_value_col(value_col):
            return None
        key_cols = [lower[k.lower()] for k in keys if k.lower() in lower]
        if date_override:
            date_col = lower.get(date_override.lower())
    else:
        if any(c in lower for c in ("name", "vessel", "vessel_name")):
            return None  # record-level deal list, not a series
        value_col = next((lower[c] for c in FALLBACK_VALUE_COLS if c in lower), None)
        if value_col is None:
            return None
        key_cols = [h for h in hdr
                    if h.lower() in ("index_name", "route", "segment", "sector", "port", "grade",
                                     "vessel_class", "tenor", "metric", "series_name")]
    if date_col is None:
        date_col = next((lower[c] for c in DATE_COLS if c in lower), None)
    if date_col is None or date_col == value_col:
        return None
    return {"value": value_col, "keys": key_cols, "date": date_col}


def _unit_for(value_col: str, hdr: list[str], row: list | None) -> str | None:
    """Unit from the value column name; else a printed unit/units cell on the newest row."""
    vl = value_col.lower()
    for rx, unit in UNIT_FROM_COL:
        if rx.search(vl):
            return unit
    if row is not None:
        for i, h in enumerate(hdr):
            if h.lower() in ("unit", "units") and i < len(row):
                u = row[i].strip()
                if len(u) >= 2 and not u.isdigit():
                    return u[:24]
    return None


def _frequency(dates: list[str]) -> tuple[str, int | None]:
    """(label, median gap in days) from the newest distinct dates."""
    ds = sorted(set(dates))[-13:]
    if len(ds) < 3:
        return "irregular", None
    gaps = sorted((dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days
                  for a, b in zip(ds, ds[1:]))
    med = gaps[len(gaps) // 2]
    if med <= 3:
        return "daily", med
    if med <= 10:
        return "weekly", med
    if med <= 45:
        return "monthly", med
    return "irregular", med


def _status(staleness: int, cadence: int) -> str:
    """fresh <= 2 cadences old; lagging <= 6; stale <= 365 days; else discontinued."""
    if staleness > 365:
        return "discontinued"
    if staleness <= cadence * 2:
        return "fresh"
    if staleness <= cadence * 6:
        return "lagging"
    return "stale"


def _humanise(col: str) -> str:
    return col.replace("_", " ").strip().capitalize()


def build_broker_series(as_of: dt.date | None = None) -> Path:
    as_of = as_of or dt.date.today()
    as_of_s = as_of.isoformat()
    con = connect()
    try:
        publishers: dict[str, list[dict]] = {}
        dropped: dict[str, str] = {}
        for path in sorted(SERIES_DIR.glob("*_series.csv")):
            family = _series_family(path.stem)
            hdr, rows = _read_csv(path)
            if not hdr or not rows:
                dropped[family] = "empty file"
                continue
            cols = _pick_columns(family, hdr)
            if cols is None:
                dropped[family] = "no defensible value column"
                continue
            di, vi = hdr.index(cols["date"]), hdr.index(cols["value"])
            ki = [hdr.index(k) for k in cols["keys"]]

            # group (date, value) by the dimension key; keep each key's newest row
            groups: dict[tuple, dict] = {}
            for r in rows:
                if di >= len(r) or vi >= len(r):
                    continue
                d = r[di].strip()[:10]
                if not re.match(r"20\d\d-\d\d-\d\d$", d) or d > as_of_s:
                    continue
                try:
                    dt.date.fromisoformat(d)
                except ValueError:
                    continue
                v = _num(r[vi])
                if v is None:
                    continue
                key = tuple(r[i].strip() if i < len(r) else "" for i in ki)
                g = groups.setdefault(key, {"pairs": [], "last_date": "", "last_row": None})
                g["pairs"].append((d, v))
                if d >= g["last_date"]:
                    g["last_date"], g["last_row"] = d, r
            if not groups:
                dropped[family] = "no numeric rows in value column"
                continue
            newest = max(g["last_date"] for g in groups.values())
            cand = [(k, g) for k, g in groups.items() if g["last_date"] == newest]
            key, g = max(cand, key=lambda kg: (len(kg[1]["pairs"]), kg[0]))
            last_date = g["last_date"]
            last_val = _num(g["last_row"][vi])

            pub = _publisher_prefix(path.stem)
            pub_display = PUBLISHER_NAMES.get(pub, pub.title())
            freq, gap = _frequency([p[0] for p in g["pairs"]])
            cadence = max(CADENCE.get(pub, 7), gap or 0)
            staleness = (as_of - dt.date.fromisoformat(last_date)).days
            md_folder = pub
            md_newest = _md_newest(md_folder)
            md_lag = ((dt.date.fromisoformat(md_newest) - dt.date.fromisoformat(last_date)).days
                      if md_newest else None)

            key_txt = " / ".join(k for k in key if k)
            label = _humanise(cols["value"]) + (f" · {key_txt}" if key_txt else "")
            publishers.setdefault(pub_display, []).append({
                "file": path.name,
                "name": family.replace("_", " ").title(),
                "label": label[:120],
                "value_col": cols["value"],
                "series_key": dict(zip(cols["keys"], key)),
                "unit": _unit_for(cols["value"], hdr, g["last_row"]),
                "frequency": freq,
                "last_value": last_val,
                "last_date": last_date,
                "history": _thin_to_weekly(g["pairs"]),
                "cadence_days": cadence,
                "staleness_days": staleness,
                "lag_vs_md_days": md_lag,
                "status": _status(staleness, cadence),
            })

        meta = meta_block(con, source_counts={
            "publishers": len(publishers),
            "series": sum(len(v) for v in publishers.values()),
            "files_dropped": len(dropped),
        })
        meta["as_of"] = as_of_s
        meta["source"] = "data/extracted/series/*_series.csv"
        meta["history"] = "3 years thinned to weekly (newest value per ISO week, max 156 weeks)"
        meta["value_selection"] = ("one documented value column per file (series.value_col) and one "
                                   "dimension key (series.series_key); never a date/year/week column; "
                                   "files without a defensible value column are dropped")
        meta["staleness"] = ("staleness_days = as_of - last_date; status fresh <= 2x cadence, lagging "
                             "<= 6x cadence, stale <= 365 days, discontinued > 365 days; cadence = "
                             "max(publisher cadence, observed median gap)")
        meta["dropped_files"] = dropped

        out = {"meta": meta,
               "publishers": sorted(publishers, key=str.lower),
               "series": publishers}
        path = OUT / "broker_series.json"
        write_json(path, out)

        # shard per publisher
        shard_dir = OUT / "broker_series"
        shard_dir.mkdir(parents=True, exist_ok=True)
        for old_shard in shard_dir.glob("*.json"):
            if old_shard.stem not in publishers:  # publisher renamed/removed since last build
                old_shard.unlink()
        for pub, series in publishers.items():
            write_json(shard_dir / f"{pub}.json",
                       {"meta": {**meta, "publisher": pub, "series": len(series)},
                        "series": series})
        n = sum(len(v) for v in publishers.values())
        print(f"broker_series: {len(publishers)} publishers, {n} series, {len(dropped)} files dropped, "
              f"{sum(len(s['history']) for v in publishers.values() for s in v)} history points")
        return path
    finally:
        con.close()


def validate_broker_series() -> list[str]:
    path = OUT / "broker_series.json"
    if not path.exists():
        return ["broker_series.json missing"]
    obj = json.loads(path.read_text(encoding="utf-8"))
    errs = validate_against({"meta": {}, "publishers": {"type": "array", "required": True},
                             "series": {"type": "dict", "required": True}}, obj)
    return errs


if __name__ == "__main__":
    build_broker_series()
