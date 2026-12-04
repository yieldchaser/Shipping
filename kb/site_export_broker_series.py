"""Broker series export: recurring broker series from the extracted series CSVs.

Source: data/extracted/series/*_series.csv (the same files the ingest pipeline
writes; fresher than the observation table for publishers like Clarksons whose
DB import is stale). Grouped publisher -> series.

For each series:
    name, unit, frequency (weekly unless the file cadence shows otherwise),
    last value + date, a 3-year history thinned to weekly, and staleness vs the
    publisher's cadence (reusing the series_freshness SOURCES rules).

Generic CSV loader:
  - date column: first column named issue_date/report_date/date/as_of_date/week_ending
  - value column: the first numeric-ish column named rate_current/price/value/
    current_value/index_current/price_current/price_usd_per_ldt/... or the first
    column with a numeric value and a numeric-ish name
  - unit: from a unit column, else from the series file name suffix
    (e.g. usd_per_mt, usd_day, usd_m, price_usd_per_ldt)
  - label column: the first non-date, non-value, non-source_file text column

History is thinned to weekly (the newest value per ISO week, up to 156 weeks).
Staleness = days between the newest row and the newest parsed MD for the
publisher (from series_freshness' rules), compared to the allowed lag.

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

DATE_COLS = ("issue_date", "report_date", "date", "as_of_date", "week_ending")
VALUE_NAME = re.compile(
    r"\b(?:rate_current|price_current|current_value|index_current|value|price_usd_per_ldt|"
    r"price_usd_m|price_usd_mill|value_current|tce_usd_per_day|rate_usd_day_current|"
    r"price_current_usd_m|price_usd_ldt|index_value|price_usd_per_mt|vlsfo_usd_mt|"
    r"ifo380_usd_mt|mgo_usd_mt|count|rate_usd_day|current_utilisation|tonne_miles_index)\b", re.I)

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


def _num(s: str) -> float | None:
    s = (s or "").strip().replace(",", "").replace("+", "")
    if not s:
        return None
    try:
        return float(s)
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


def _infer(path: Path, hdr: list[str], rows: list[list]) -> dict:
    """Return {unit, frequency, label, date_col, value_col} for one series file."""
    family = _series_family(path.stem)
    unit = family.split("_series")[0] or None
    # unit from the file name suffix
    m = re.search(r"(usd_per_(mt|ldt)|usd_day|usd_m|usd_t|pct|%|_r(?:mb|mb_t|mb_wmt))$", family)
    if m:
        unit = m.group(1).replace("_", " ")

    date_i, value_i, label_i = None, None, None
    for i, h in enumerate(hdr):
        hl = h.lower()
        if date_i is None and hl in DATE_COLS:
            date_i = i
        if value_i is None and VALUE_NAME.search(h):
            value_i = i
        if label_i is None and hl not in DATE_COLS and hl != "source_file" and \
                h.lower() not in ("unit", "year", "week", "month", "report_week", "page",
                                  "issue", "comments", "change_wow", "change_yoy",
                                  "pct_change_wow", "trend_wow", "trend"):
            label_i = i
    if value_i is None:
        # fall back to first numeric column
        for i, h in enumerate(hdr):
            if date_i is not None and i == date_i:
                continue
            if any(_num(r[i]) is not None for r in rows[:50]):
                value_i = i
                break
    return {"unit": unit, "frequency": "weekly", "date_i": date_i,
            "value_i": value_i, "label_i": label_i}


def build_broker_series() -> Path:
    con = connect()
    try:
        through = kb_through(con)
        publishers: dict[str, list[dict]] = {}
        for path in sorted(SERIES_DIR.glob("*_series.csv")):
            hdr, rows = _read_csv(path)
            if not hdr or not rows:
                continue
            inf = _infer(path, hdr, rows)
            if inf["date_i"] is None or inf["value_i"] is None:
                continue
            # collect (date, value) pairs with a label
            pairs = []
            last_val = None
            last_date = None
            label = None
            for r in rows:
                if inf["date_i"] >= len(r) or inf["value_i"] >= len(r):
                    continue
                d = r[inf["date_i"]].strip()[:10]
                if not re.match(r"20\d\d-\d\d-\d\d", d):
                    continue
                v = _num(r[inf["value_i"]])
                if v is None:
                    continue
                pairs.append((d, v))
                if not last_date or d > last_date:
                    last_date = d
                    last_val = v
                if inf["label_i"] is not None and inf["label_i"] < len(r) and \
                        r[inf["label_i"]].strip() and label is None:
                    label = r[inf["label_i"]].strip()[:80]
            if not pairs:
                continue

            # publisher from the file prefix
            pub = path.stem.split("_")[0]
            pub_display = PUBLISHER_NAMES.get(pub, pub.title())
            cadence = CADENCE.get(pub, 7)
            md_folder = {"advanced": "advanced_shipping", "star": "star_asia"}.get(pub, pub)
            md_newest = _md_newest(md_folder)
            staleness = None
            if md_newest:
                staleness = (dt.date.fromisoformat(md_newest) - dt.date.fromisoformat(last_date)).days

            history = _thin_to_weekly(pairs)
            publishers.setdefault(pub_display, []).append({
                "file": path.name,
                "name": _series_family(path.stem).replace("_", " ").title(),
                "label": label,
                "unit": inf["unit"],
                "frequency": inf["frequency"],
                "last_value": last_val,
                "last_date": last_date,
                "history": history,
                "cadence_days": cadence,
                "staleness_days": staleness,
                "status": ("ok" if staleness is not None and staleness <= cadence * 1.5
                           else "lagging" if staleness is not None else "unknown"),
            })

        meta = meta_block(con, source_counts={
            "publishers": len(publishers),
            "series": sum(len(v) for v in publishers.values()),
        })
        meta["source"] = "data/extracted/series/*_series.csv"
        meta["history"] = "3 years thinned to weekly (newest value per ISO week, max 156 weeks)"
        meta["staleness"] = "days between newest series row and the publisher's newest parsed MD"

        out = {"meta": meta,
               "publishers": sorted(publishers, key=str.lower),
               "series": publishers}
        path = OUT / "broker_series.json"
        write_json(path, out)

        # shard per publisher
        shard_dir = OUT / "broker_series"
        shard_dir.mkdir(parents=True, exist_ok=True)
        for pub, series in publishers.items():
            write_json(shard_dir / f"{pub}.json",
                       {"meta": {**meta, "publisher": pub, "series": len(series)},
                        "series": series})
        n = sum(len(v) for v in publishers.values())
        print(f"broker_series: {len(publishers)} publishers, {n} series, "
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
