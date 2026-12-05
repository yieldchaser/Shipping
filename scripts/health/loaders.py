"""Load raw market series for the Market Health v2 pipeline.

All paths are relative to the repo root (REPO_ROOT is auto-detected as the
git root of this checkout). Every loader returns a pandas Series indexed by
pd.Timestamp (UTC midnight, week-normalized later by the caller), already
cleaned of commas/dollar signs and sorted.

Anti-fabrication: no numbers are invented here. A missing file or a column
that does not exist raises FileNotFoundError/KeyError so the caller can mark
the pillar n/a instead of guessing.
"""
from __future__ import annotations

import csv
import io
import json
import os
import subprocess
from datetime import datetime, timezone

import pandas as pd

REPO_ROOT = None


def _repo_root() -> str:
    global REPO_ROOT
    if REPO_ROOT is not None:
        return REPO_ROOT
    # git root of the current checkout (worktrees resolve correctly)
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        REPO_ROOT = out
    except Exception:
        REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    return REPO_ROOT


def _path(*parts: str) -> str:
    return os.path.join(_repo_root(), *parts)


def _num(x) -> float | None:
    """Parse a messy numeric cell -> float or None. Never raises."""
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip()
    if not s:
        return None
    s = s.replace(",", "").replace("$", "").replace("%", "").replace(" ", "")
    if s in {"", "-", "--", "n/a", "N/A", "na", "null", "None"}:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def read_csv_date_value(path: str, date_col: str, value_col: str,
                        date_fmt: str | None = None) -> pd.Series:
    """Read a simple date,value csv. Returns Series indexed by Timestamp.

    Accepts ISO or dd-mm-yyyy dates. Uses csv module (robust to quoted
    numbers with commas) and never loads the whole file through pandas
    unless it is small.
    """
    full = _path(path)
    if not os.path.exists(full):
        raise FileNotFoundError(f"missing {path}")
    dates: list[pd.Timestamp] = []
    vals: list[float] = []
    with open(full, encoding="utf-8", errors="replace", newline="") as f:
        for row in csv.DictReader(f):
            if date_col not in row or value_col not in row:
                raise KeyError(f"{path}: no col {date_col}/{value_col}; got {list(row)}")
            d = row[date_col].strip()
            if not d:
                continue
            try:
                if date_fmt:
                    ts = pd.Timestamp(datetime.strptime(d, date_fmt))
                elif "-" in d and len(d.split("-")[0]) == 4:
                    ts = pd.Timestamp(d)
                else:
                    ts = pd.Timestamp(datetime.strptime(d, "%d-%m-%Y"))
            except ValueError:
                continue
            v = _num(row[value_col])
            if v is None:
                continue
            dates.append(ts)
            vals.append(v)
    s = pd.Series(vals, index=pd.DatetimeIndex(dates), name=os.path.basename(path))
    return s[~s.index.duplicated(keep="last")].sort_index()


def read_indices_csv(path: str) -> pd.Series:
    """data/indices/*_historical.csv files (Date,Index,...)."""
    return read_csv_date_value(path, "Date", "Index")


def bdi() -> pd.Series:
    return read_indices_csv("data/indices/bdiy_historical.csv")


def capesize() -> pd.Series:
    return read_indices_csv("data/indices/cape_historical.csv")


def panamax() -> pd.Series:
    return read_indices_csv("data/indices/panama_historical.csv")


def supramax() -> pd.Series:
    return read_indices_csv("data/indices/suprama_historical.csv")


def handysize() -> pd.Series:
    return read_indices_csv("data/indices/handysize_historical.csv")


def dirtytanker() -> pd.Series:
    return read_indices_csv("data/indices/dirtytanker_historical.csv")


def cleantanker() -> pd.Series:
    return read_indices_csv("data/indices/cleantanker_historical.csv")


def drewry_wci() -> pd.Series:
    return read_csv_date_value("data/indices/drewry_wci_historical.csv",
                               "date", "composite_index")


def capital_link_container() -> pd.Series:
    return read_csv_date_value("data/indices/capital_link_container_clci.csv",
                               "date", "close")


def fbx() -> pd.Series:
    return read_csv_date_value("data/indices/fbx_historical.csv", "Date", "Index")


def blng() -> pd.Series:
    return read_indices_csv("data/indices/blng_historical.csv")


def blpg() -> pd.Series:
    return read_indices_csv("data/indices/blpg_historical.csv")


def _read_csv_rows(path: str, max_attempts: int = 5) -> list[dict]:
    """Robust csv read with retry (the file can be mid-write in a concurrent
    workflow)."""
    last_err = None
    for attempt in range(max_attempts):
        try:
            with open(path, encoding="utf-8", errors="replace", newline="") as f:
                return list(csv.DictReader(f))
        except OSError as e:
            last_err = e
            import time
            time.sleep(2 * (attempt + 1))
    raise OSError(f"failed to read {path} after {max_attempts} attempts: {last_err}")


def _fearnpulse_labels() -> dict[str, pd.Series]:
    """Read fearnpulse_rates_full.csv once, group by (label,unit) -> Series."""
    full = _path("data/derived/fearnpulse_rates_full.csv")
    if not os.path.exists(full):
        raise FileNotFoundError("missing data/derived/fearnpulse_rates_full.csv")
    groups: dict[str, list] = {}
    for row in _read_csv_rows(full):
        key = f"{row['label']}|{row['unit']}"
        try:
            ts = pd.Timestamp(row["date"])
        except ValueError:
            continue
        v = _num(row["rate"])
        if v is None:
            continue
        groups.setdefault(key, []).append((ts, v))
    out: dict[str, pd.Series] = {}
    for key, pairs in groups.items():
        pairs.sort(key=lambda x: x[0])
        s = pd.Series([v for _, v in pairs],
                      index=pd.DatetimeIndex([ts for ts, _ in pairs]),
                      name=key)
        s = s[~s.index.duplicated(keep="last")].sort_index()
        out[key] = s
    return out


_FEARNPULSE_CACHE: dict[str, pd.Series] | None = None


def _fearnpulse(label: str, unit: str = "usd") -> pd.Series:
    global _FEARNPULSE_CACHE
    if _FEARNPULSE_CACHE is None:
        _FEARNPULSE_CACHE = _fearnpulse_labels()
    key = f"{label}|{unit}"
    if key not in _FEARNPULSE_CACHE:
        # fall back to any unit for this label
        matches = [k for k in _FEARNPULSE_CACHE if k.startswith(label + "|")]
        if not matches:
            raise KeyError(f"fearnpulse label {label} not found")
        key = matches[0]
    return _FEARNPULSE_CACHE[key]


def fearnpulse_dry() -> dict[str, pd.Series]:
    """Bulk TC series by segment -> weekly Series (usd/day)."""
    out = {}
    # capesize 180k is the longest bulk series (1977+); use 182k if present too
    out["capesize"] = _fearnpulse("BULK_TC_CAPESIZE_180_000_DWT")
    out["panamax"] = _fearnpulse("BULK_TC_PANAMAX_75_000_DWT")
    out["supramax"] = _fearnpulse("BULK_TC_SUPRAMAX_58_000_DWT")
    out["handysize"] = _fearnpulse("BULK_TC_HANDYSIZE_38_000_DWT")
    return out


def fearnpulse_tanker() -> dict[str, pd.Series]:
    """Route TCE series per tanker segment (usd/day, tce unit).

    Note: the tce unit rows stop 2023-04-25. Use fearnpulse_tanker_ws()
    for live series to today.
    """
    vlcc = _fearnpulse("TANK_VLCC_MEG_FEAST", unit="tce")
    suez = _fearnpulse("TANK_SUEZMAX_WAFR_UKC", unit="tce")
    afra = _fearnpulse("TANK_AFRAMAX_CBS_USG", unit="tce")
    return {"vlcc": vlcc, "suezmax": suez, "aframax": afra}


def fearnpulse_tanker_ws() -> dict[str, pd.Series]:
    """Live tanker WS assessments per segment from the daily routes JSON
    (2018-05 -> 2026-12). WS is a valid rate measure; percentiles and
    momentums are scale-free."""
    full = _path("data/derived/fearnleys_tanker_routes_daily.json")
    if not os.path.exists(full):
        raise FileNotFoundError("missing data/derived/fearnleys_tanker_routes_daily.json")
    with open(full, encoding="utf-8", errors="replace") as f:
        d = json.load(f)
    series = d["series"]
    route_key = {
        "vlcc": "TANK_VLCC_MEG_FEAST",
        "suezmax": "TANK_SUEZMAX_WAFR_UKC",
        "aframax": "TANK_AFRAMAX_CBS_USG",
    }
    out = {}
    for seg, key in route_key.items():
        meta = series[key]
        if meta["unit"] != "ws":
            raise KeyError(f"{key} unit is {meta['unit']}, expected ws")
        pts = meta["pts"]
        idx = pd.DatetimeIndex([pd.Timestamp(x[0], unit="ms") for x in pts])
        vals = [float(x[1]) for x in pts]
        s = pd.Series(vals, index=idx, name=key)
        s = s[~s.index.duplicated(keep="last")].sort_index()
        out[seg] = s
    return out


def fearnpulse_lng() -> pd.Series:
    # Longest LNG spot-ish series: 155_165 TFDE spot west.
    return _fearnpulse("LNG_BROKER_SPOT_WEST_155_165_TFDE", unit="usd")


def fearnpulse_vlgc() -> pd.Series:
    return _fearnpulse("LPG_SPOT_VLGC_84_000_CBM", unit="usd")


def vessel_valuations() -> pd.DataFrame:
    """Return df[date, category, tenor_type, vessel_class, valuation_usd_m]."""
    full = _path("data/derived/vessel_valuations.csv")
    if not os.path.exists(full):
        raise FileNotFoundError("missing data/derived/vessel_valuations.csv")
    with open(full, encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))
    recs = []
    for r in rows:
        v = _num(r.get("valuation_usd_m"))
        if v is None:
            continue
        try:
            ts = pd.Timestamp(r["date"])
        except (ValueError, KeyError):
            continue
        recs.append((ts, r["category"], r["tenor_type"], r["vessel_class"], v))
    df = pd.DataFrame(recs, columns=["date", "category", "tenor_type", "vessel_class", "value"])
    return df.sort_values("date")


def scrappage_prices() -> pd.DataFrame:
    """df[date, dry_*, tanker_*, container_*] columns."""
    full = _path("data/derived/scrappage_prices.csv")
    if not os.path.exists(full):
        raise FileNotFoundError("missing data/derived/scrappage_prices.csv")
    with open(full, encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))
    recs = []
    for r in rows:
        try:
            ts = pd.Timestamp(r["date"])
        except (ValueError, KeyError):
            continue
        rec = {"date": ts}
        for k, v in r.items():
            if k == "date":
                continue
            nv = _num(v)
            if nv is not None:
                rec[k] = nv
        recs.append(rec)
    return pd.DataFrame(recs).sort_values("date")


def iron_ore_restocking() -> pd.DataFrame:
    full = _path("data/derived/iron_ore_restocking.csv")
    if not os.path.exists(full):
        raise FileNotFoundError("missing data/derived/iron_ore_restocking.csv")
    with open(full, encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))
    recs = []
    for r in rows:
        try:
            ts = pd.Timestamp(r["date"])
        except (ValueError, KeyError):
            continue
        rec = {"date": ts}
        for k, v in r.items():
            if k == "date":
                continue
            nv = _num(v)
            if nv is not None:
                rec[k] = nv
        recs.append(rec)
    return pd.DataFrame(recs).sort_values("date")


def time_charter_rates() -> pd.DataFrame:
    full = _path("data/derived/time_charter_rates.csv")
    if not os.path.exists(full):
        raise FileNotFoundError("missing data/derived/time_charter_rates.csv")
    with open(full, encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))
    recs = []
    for r in rows:
        try:
            ts = pd.Timestamp(r["date"])
        except (ValueError, KeyError):
            continue
        rec = {"date": ts}
        for k, v in r.items():
            if k == "date":
                continue
            nv = _num(v)
            if nv is not None:
                rec[k] = nv
        recs.append(rec)
    return pd.DataFrame(recs).sort_values("date")


def sgx_futures(segment: str) -> pd.DataFrame:
    """SGX futures: df[date, expiry_date, price]. segment in
    cape/panamax/supramax/handysize."""
    full = _path(f"data/futures/sgx_{segment}_futures.csv")
    if not os.path.exists(full):
        raise FileNotFoundError(f"missing {full}")
    with open(full, encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))
    recs = []
    for r in rows:
        v = _num(r.get("price"))
        if v is None:
            continue
        try:
            ts = pd.Timestamp(r["date"])
        except (ValueError, KeyError):
            continue
        # expiry_date format 30-01-2032
        ed = r.get("expiry_date", "").strip()
        try:
            expiry = pd.Timestamp(datetime.strptime(ed, "%d-%m-%Y"))
        except ValueError:
            continue
        recs.append({"date": ts, "expiry": expiry, "price": v})
    return pd.DataFrame(recs).sort_values("date")


def bdry_ff() -> pd.Series:
    return read_csv_date_value("data/futures/bdryff_history.csv", "date", "value")


def bwet_ff() -> pd.Series:
    return read_csv_date_value("data/futures/bwetff_history.csv", "date", "value")


def bdry_daily() -> pd.Series:
    return read_csv_date_value("data/etf/BDRY_Daily.csv", "Rate Date", "Premium/Discount")


def bwet_daily() -> pd.Series:
    return read_csv_date_value("data/etf/BWET_Daily.csv", "Rate Date", "Premium/Discount")


def bdry_price() -> pd.Series:
    """BDRY ETF price (close) from bdry_liquidity.csv, 2018+.

    NOTE: bdry_daily()/bwet_daily() above return the Premium/Discount
    percentage, NOT the price — that series is only valid for the
    premium/discount feature, not for return computations. This loader
    gives the actual ETF close for forward-return math (e.g. cycle.py
    bdry_fwd)."""
    return read_csv_date_value("data/etf/bdry_liquidity.csv", "date", "close")


def bwet_price() -> pd.Series:
    return read_csv_date_value("data/etf/bwet_liquidity.csv", "date", "close")


def ffa_live() -> pd.DataFrame:
    """ffa_live/daily.csv: forward settles per segment/tenor since 2026-09."""
    full = _path("data/ffa_live/daily.csv")
    if not os.path.exists(full):
        raise FileNotFoundError("missing data/ffa_live/daily.csv")
    with open(full, encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))
    return pd.DataFrame(rows).sort_values("date") if rows else pd.DataFrame()


def sentiment_units() -> pd.DataFrame:
    """data/sentiment/units.jsonl.gz (or .jsonl) -> df of sentiment units.

    Empty (0 rows) if the file is missing or empty; the caller then marks
    the sentiment pillar n/a.
    """
    gz = _path("data/sentiment/units.jsonl.gz")
    plain = _path("data/sentiment/units.jsonl")
    target = None
    if os.path.exists(gz):
        target = gz
    elif os.path.exists(plain):
        target = plain
    else:
        return pd.DataFrame()
    rows = []
    opener = io.TextIOWrapper
    if target.endswith(".gz"):
        import gzip
        with gzip.open(target, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    else:
        with open(target, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    return pd.DataFrame(rows)


def sentiment_composite() -> dict:
    """data/kb_site/sentiment.json -> dict, or {} if missing."""
    full = _path("data/kb_site/sentiment.json")
    if not os.path.exists(full):
        return {}
    with open(full, encoding="utf-8", errors="replace") as f:
        try:
            return json.load(f)
        except ValueError:
            return {}


def now_utc() -> pd.Timestamp:
    """Injection point for tests: the pipeline stamps all 'as_of' with this."""
    return pd.Timestamp(datetime.now(timezone.utc).replace(tzinfo=None))
