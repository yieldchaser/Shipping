"""Market Health v2 — per-segment pillar computation.

Each pillar is a percentile (0-100) of the segment's own history (trailing
10 years, or since data starts if shorter). All percentiles are point-in-time
(expanding/rolling, no look-ahead). Missing pillars are null and reweighted
by the caller; they are never imputed.

Pillars (weights fixed and documented in WEIGHTS):
  spot_momentum    4w + 13w rate change percentiles
  rate_level       rate level percentile vs its 10y history
  term_structure   short vs long TC ratio percentile (contango/backwardation)
  asset_values     secondhand S&P 5y valuation percentile
  supply           n/a: no orderbook/fleet history in data/ (snapshot reported
                   separately as supply_snapshot, never scored)
  demand_flow      3m-sum YoY of defensible monthly cargo flows, percentile
                   vs own 10y monthly history (dry segments only)
  broker_sentiment 4-week mean broker tone (data/kb_site/sentiment.json,
                   -2..+2) percentile vs its trailing 5y history
  positioning      port congestion z-score percentile (Signal/AIS)

Composites: Dry Bulk uses BDI weights (BCI 40 / BPI 30 / BSI 20 / BHSI 10).
Tanker composite uses approximate fleet weights (VLCC .30, Suezmax .25,
Aframax .25, MR/LR1 .20). All Shipping = mean of the four group composites.
"""
from __future__ import annotations

import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loaders as L  # noqa: E402

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

WEIGHTS = {
    "spot_momentum": 0.20,
    "rate_level": 0.20,
    "term_structure": 0.15,
    "asset_values": 0.15,
    "supply": 0.10,
    "demand_flow": 0.10,
    "broker_sentiment": 0.05,
    "positioning": 0.05,
}
WEIGHT_SUM = sum(WEIGHTS.values())

# 10-year rolling window in weeks; min periods before a percentile is valid.
WINDOW_WEEKS = 520
MIN_WEEKS = 156

# BDI weights for the dry composite (Baltic official since 2018-07).
BDI_WEIGHTS = {"capesize": 0.40, "panamax": 0.30, "supramax": 0.20, "handysize": 0.10}
TANKER_WEIGHTS = {"vlcc": 0.30, "suezmax": 0.25, "aframax": 0.25, "mr_clean": 0.20}

# Provenance registry: (pillar, segment) -> {source_path, series, method,
# last_obs, ...}. Filled by the builders below, reset by compute_all_pillars,
# read by build_health to publish per-pillar source / as-of / method.
REGISTRY: dict[tuple[str, str], dict] = {}

RATE_METHOD = ("percentile of the latest weekly (Friday, last obs) value vs the "
               "preceding {w} weekly values (current excluded; strict less-than "
               "rank; min {m} obs)")


def _reg(pillar: str, seg: str, source_path: str, series: str, method: str,
         raw: pd.Series | None = None, **extra) -> None:
    rec = {"source_path": source_path, "series": series, "method": method}
    if raw is not None:
        raw = raw.dropna()
        if len(raw):
            rec["last_obs"] = str(raw.index[-1].date())
    rec.update(extra)
    REGISTRY[(pillar, seg)] = rec


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def weekly(s: pd.Series) -> pd.Series:
    """Resample daily->weekly (Friday) taking the last observation."""
    s = s.dropna()
    if len(s) == 0:
        return s
    return s.resample("W-FRI").last().dropna()


def roc(s: pd.Series, n: int) -> pd.Series:
    return (s / s.shift(n) - 1.0) * 100.0


def rolling_pct(s: pd.Series, window: int = WINDOW_WEEKS,
                min_periods: int = MIN_WEEKS) -> pd.Series:
    """Point-in-time percentile: rank of current value against the trailing
    window (current observation excluded). 0-100."""
    s = s.dropna()
    if len(s) < 2:
        return pd.Series(dtype=float)
    # short histories still get a percentile, over at least half their data
    min_periods = min(min_periods, max(52, len(s) // 2))

    def _pct(x):
        n = len(x) - 1
        if n < 1:
            return float("nan")
        return (x[:-1] < x[-1]).sum() / n * 100.0

    return s.rolling(window, min_periods=min_periods).apply(_pct, raw=True)


def _as_of(series_map: dict[str, pd.Series]) -> dict[str, str]:
    """Latest data date per pillar series -> meta.as_of."""
    out = {}
    for k, s in series_map.items():
        s = s.dropna()
        if len(s):
            out[k] = str(s.index[-1].date())
    return out


# ---------------------------------------------------------------------------
# Raw series builders (one per pillar)
# ---------------------------------------------------------------------------


def build_rate_series() -> dict[str, pd.Series]:
    """Weekly spot rate per segment (index level or TCE/WS)."""
    fp_dry = L.fearnpulse_dry()
    fp_tank_ws = L.fearnpulse_tanker_ws()
    out = {
        "capesize": weekly(fp_dry["capesize"]),
        "panamax": weekly(fp_dry["panamax"]),
        "supramax": weekly(fp_dry["supramax"]),
        # handysize: fp 38k only from 2023; use BHSI index (2008+) for depth
        "handysize": weekly(L.handysize()),
        # tanker: WS assessments run live to 2026-12 (TCE twin stops 2023-04)
        "vlcc": weekly(fp_tank_ws["vlcc"]),
        "suezmax": weekly(fp_tank_ws["suezmax"]),
        "aframax": weekly(fp_tank_ws["aframax"]),
        "mr_clean": weekly(L.cleantanker()),
        "lng": weekly(L.fearnpulse_lng()),
        "vlgc": weekly(L.fearnpulse_vlgc()),
        "container": weekly(L.drewry_wci()),
    }
    fp = "data/derived/fearnpulse_rates_full.csv"
    tk = "data/derived/fearnleys_tanker_routes_daily.json"
    # (source_path, series description, raw series, machine-readable locator)
    src = {
        "capesize": (fp, "BULK_TC_CAPESIZE_180_000_DWT (usd/day TC)", fp_dry["capesize"],
                     {"file_format": "fearnpulse_csv", "label": "BULK_TC_CAPESIZE_180_000_DWT", "unit": "usd"}),
        "panamax": (fp, "BULK_TC_PANAMAX_75_000_DWT (usd/day TC)", fp_dry["panamax"],
                    {"file_format": "fearnpulse_csv", "label": "BULK_TC_PANAMAX_75_000_DWT", "unit": "usd"}),
        "supramax": (fp, "BULK_TC_SUPRAMAX_58_000_DWT (usd/day TC)", fp_dry["supramax"],
                     {"file_format": "fearnpulse_csv", "label": "BULK_TC_SUPRAMAX_58_000_DWT", "unit": "usd"}),
        "handysize": ("data/indices/handysize_historical.csv", "BHSI index (col Index)", L.handysize(),
                      {"file_format": "csv", "date_col": "Date", "value_col": "Index"}),
        "vlcc": (tk, "TANK_VLCC_MEG_FEAST (Worldscale)", fp_tank_ws["vlcc"],
                 {"file_format": "tanker_routes_json", "label": "TANK_VLCC_MEG_FEAST", "unit": "ws"}),
        "suezmax": (tk, "TANK_SUEZMAX_WAFR_UKC (Worldscale)", fp_tank_ws["suezmax"],
                    {"file_format": "tanker_routes_json", "label": "TANK_SUEZMAX_WAFR_UKC", "unit": "ws"}),
        "aframax": (tk, "TANK_AFRAMAX_CBS_USG (Worldscale)", fp_tank_ws["aframax"],
                    {"file_format": "tanker_routes_json", "label": "TANK_AFRAMAX_CBS_USG", "unit": "ws"}),
        "mr_clean": ("data/indices/cleantanker_historical.csv", "Baltic clean tanker index (col Index)",
                     L.cleantanker(), {"file_format": "csv", "date_col": "Date", "value_col": "Index"}),
        "lng": (fp, "LNG_BROKER_SPOT_WEST_155_165_TFDE (usd/day)", L.fearnpulse_lng(),
                {"file_format": "fearnpulse_csv", "label": "LNG_BROKER_SPOT_WEST_155_165_TFDE", "unit": "usd"}),
        "vlgc": (fp, "LPG_SPOT_VLGC_84_000_CBM (usd/day)", L.fearnpulse_vlgc(),
                 {"file_format": "fearnpulse_csv", "label": "LPG_SPOT_VLGC_84_000_CBM", "unit": "usd"}),
        "container": ("data/indices/drewry_wci_historical.csv", "Drewry WCI composite_index", L.drewry_wci(),
                      {"file_format": "csv", "date_col": "date", "value_col": "composite_index"}),
    }
    for seg, (path, series, raw, loc) in src.items():
        common = dict(window_weeks=WINDOW_WEEKS, locator=loc)
        _reg("rate_level", seg, path, series,
             RATE_METHOD.format(w=WINDOW_WEEKS, m="min(156, max(52, n/2))")
             + "; weekly = last obs of each Friday-ending week",
             raw=raw, **common)
        _reg("spot_momentum", seg, path, series,
             "mean of two percentiles: 4-week and 13-week % rate change, each ranked "
             f"vs the preceding {WINDOW_WEEKS} weekly values (current excluded)",
             raw=raw, **common)
    return out


def build_term_structure_series() -> dict[str, pd.Series]:
    """Weekly short/long TC ratio - 1 per segment from time_charter_rates.csv.

    Positive = backwardation (prompt premium = tight), which historically
    marks a strong market.
    """
    tc = L.time_charter_rates()
    pairs = {
        "capesize": ("capesize_4_6m_avg", "capesize_2y_avg"),
        "panamax": ("panamax_4_6m_avg", "panamax_2y_avg"),
        "supramax": ("supramax_4_6m_avg", "supramax_2y_avg"),
        "handysize": ("handysize_4_6m_avg", "handysize_2y_avg"),
        "vlcc": ("vlcc_1y", "vlcc_2y"),
        "suezmax": ("suezmax_1y", "suezmax_2y"),
        "aframax": ("aframax_1y", "aframax_2y"),
        "mr_clean": ("mr_1y", "mr_2y"),
    }
    out = {}
    for seg, (short, long) in pairs.items():
        if short not in tc.columns or long not in tc.columns:
            continue
        sub = tc[["date", short, long]].dropna()
        if len(sub) == 0:
            continue
        s = pd.Series(sub[short].values, index=pd.DatetimeIndex(sub["date"]))
        l = pd.Series(sub[long].values, index=pd.DatetimeIndex(sub["date"]))
        ratio = (s / l - 1.0) * 100.0
        out[seg] = weekly(ratio)
        _reg("term_structure", seg, "data/derived/time_charter_rates.csv",
             f"({short} / {long} - 1) * 100", "short/long TC ratio, weekly last obs",
             raw=ratio)
    return out


# Dry S&P 5y quotes: the legacy generic series (tenor DRY-5) stops 2026-02-04;
# from that date the source publishes Japanese-built / Chinese-built quotes.
# On the overlap date the legacy value equals the Japanese-built quote for
# every class, so the Japanese-built series is chained onto the legacy one
# only if that equality holds at run time (otherwise the legacy series is left
# stale and the stale as-of is reported).
DRY_SPLICE = {
    "capesize": ("Capesize", "Capesize (Japanese)"),
    "panamax": ("Kamsarmax", "Kamsarmax (Japanese)"),
    "supramax": ("Ultramax", "Ultramax (Japanese)"),
    "handysize": ("Handysize", "Handysize (Japanese)"),
}


def _val_series(vv: pd.DataFrame, cls: str, tenor: str) -> pd.Series:
    sub = vv[(vv.vessel_class == cls) & (vv.tenor_type == tenor)].dropna()
    s = pd.Series(sub["value"].values, index=pd.DatetimeIndex(sub["date"]))
    return s[~s.index.duplicated(keep="last")].sort_index()


def build_asset_series() -> dict[str, pd.Series]:
    """Weekly secondhand S&P 5y valuation per segment (USD m)."""
    vv = L.vessel_valuations()
    classes = {
        "capesize": ("Capesize", "DRY-5"),
        "panamax": ("Kamsarmax", "DRY-5"),
        "supramax": ("Ultramax", "DRY-5"),
        "handysize": ("Handysize", "DRY-5"),
        "vlcc": ("VLCC", "WET-5"),
        "suezmax": ("Suezmax", "WET-5"),
        "aframax": ("Aframax / LR2", "WET-5"),
        "mr_clean": ("MR", "WET-5"),
    }
    path = "data/derived/vessel_valuations.csv"
    out = {}
    for seg, (cls, tenor) in classes.items():
        s = _val_series(vv, cls, tenor)
        if len(s) == 0:
            continue
        series = f"category S&P, tenor {tenor}, class {cls}"
        method = "5y-old secondhand value USD m; weekly last obs"
        extra = {}
        if seg in DRY_SPLICE:
            new_cls = DRY_SPLICE[seg][1]
            n = _val_series(vv, new_cls, "DRY-5-JP")
            overlap = s.index.intersection(n.index)
            if len(n) and len(overlap) and all(abs(s[d] - n[d]) < 1e-9 for d in overlap):
                s = pd.concat([s, n[n.index > s.index[-1]]]).sort_index()
                series += f" + {new_cls} (tenor DRY-5-JP) after {overlap[-1].date()}"
                method += (f"; legacy series chained to the Japanese-built quote "
                           f"because both are identical on the overlap date "
                           f"{overlap[-1].date()} (value {s[overlap[-1]]})")
                extra["spliced_at"] = str(overlap[-1].date())
            else:
                extra["splice_note"] = ("Japanese-built series exists but does not "
                                        "match the legacy series on the overlap date; "
                                        "not chained")
        out[seg] = weekly(s)
        _reg("asset_values", seg, path, series, method, raw=s, **extra)
    return out


CARGO_PATH = "data/cargo/cargo_frontend_summary.json"

# Segment -> monthly flows judged defensible as that segment's cargo demand.
# Handysize, tankers, gas and container are deliberately absent (see
# DEMAND_NA_NOTES): no segment-specific flow series is in data/.
DEMAND_MAP = {
    "capesize": ["pilbara_iron_ore", "brazil_iron_ore"],
    "panamax": ["newcastle_coal", "indonesia_coal", "brazil_soybeans"],
    "supramax": ["indonesia_coal", "brazil_soybeans"],
}

DEMAND_LABELS = {
    "pilbara_iron_ore": ("pilbara_iron_ore.pilbara_iron_ore_monthly_raw",
                         "Pilbara iron ore exports, Port Hedland + Dampier (Mt/month)"),
    "brazil_iron_ore": ("brazil_exports.monthly_raw['Iron Ore']",
                        "Brazil iron ore exports (Mt/month)"),
    "newcastle_coal": ("newcastle_coal.monthly_raw",
                       "Port of Newcastle coal throughput (Mt/month)"),
    "indonesia_coal": ("indonesia_coal.monthly_raw",
                       "Indonesia coal exports (Mt/month)"),
    "brazil_soybeans": ("brazil_exports.monthly_raw['Soybeans']",
                        "Brazil soybean exports (Mt/month)"),
}

DEMAND_NA_NOTES = {
    "handysize": "No handysize-specific monthly cargo flow in data/cargo (minor-bulk and "
                 "Argentina grain series are too short or not mapped to a size); not scored.",
    "vlcc": "Only partial crude flows exist (Brazil crude monthly, US crude weekly EIA); a "
            "one- or two-exporter proxy is not a defensible VLCC demand measure; not scored.",
    "suezmax": "Only partial crude flows exist (Brazil crude monthly, US crude weekly EIA); a "
               "one- or two-exporter proxy is not a defensible Suezmax demand measure; not scored.",
    "aframax": "Only partial crude flows exist (Brazil crude monthly, US crude weekly EIA); a "
               "one- or two-exporter proxy is not a defensible Aframax demand measure; not scored.",
    "mr_clean": "No clean product flow series in data/cargo; not scored.",
    "lng": "No LNG export/import volume series in data/cargo; not scored.",
    "vlgc": "No LPG export volume series in data/cargo; not scored.",
    "container": "No container trade volume series in data/cargo; not scored.",
}


def _monthly_flow_series() -> dict[str, pd.Series]:
    """Monthly flow series (month-start index, Mt) from cargo_frontend_summary."""
    path = os.path.join(L._repo_root(), CARGO_PATH)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8", errors="replace") as f:
        d = json.load(f)

    def _to_series(mdict):
        if not isinstance(mdict, dict):
            return pd.Series(dtype=float)
        idx, vals = [], []
        for ym, v in mdict.items():
            if v is None:
                continue
            try:
                ts = pd.Timestamp(ym[:7] + "-01")
            except ValueError:
                continue
            idx.append(ts)
            vals.append(float(v))
        s = pd.Series(vals, index=pd.DatetimeIndex(idx)).sort_index()
        return s[~s.index.duplicated(keep="last")]

    brazil = d.get("brazil_exports", {}).get("monthly_raw", {})
    raw = {
        "pilbara_iron_ore": d.get("pilbara_iron_ore", {}).get("pilbara_iron_ore_monthly_raw"),
        "brazil_iron_ore": brazil.get("Iron Ore"),
        "newcastle_coal": d.get("newcastle_coal", {}).get("monthly_raw"),
        "indonesia_coal": d.get("indonesia_coal", {}).get("monthly_raw"),
        "brazil_soybeans": brazil.get("Soybeans"),
    }
    out = {}
    for k, m in raw.items():
        s = _to_series(m)
        if len(s):
            out[k] = s
    return out


def build_demand_series() -> dict[str, pd.Series]:
    """Per-flow demand percentile on a month-end index (0-100).

    Metric: YoY change of the trailing 3-month sum, ranked against its own
    trailing 120 months (min 36). The value is stamped at month end; the real
    publication lag (weeks) is not modelled, so history carries a small
    look-ahead. Requires contiguous months (gaps are left NaN, not filled).
    """
    out = {}
    for k, s in _monthly_flow_series().items():
        full = s.reindex(pd.date_range(s.index[0], s.index[-1], freq="MS"))
        r3 = full.rolling(3).sum()
        yoy = (r3 / r3.shift(12) - 1.0) * 100.0
        pct = rolling_pct(yoy, window=120, min_periods=36)
        pct.index = pct.index + pd.offsets.MonthEnd(0)
        out[k] = pct
        out[k].attrs["last_month"] = str(s.index[-1].date())[:7]
        out[k].attrs["n_months"] = int(len(s))
    return out


_POSITIONING_RAW: dict[str, pd.Series] = {}


def build_positioning_series() -> dict[str, pd.Series]:
    """Weekly average port-stress z-score per asset class (dry/tankers/lng)."""
    path = os.path.join(L._repo_root(), "data/derived/port_stress_summary.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8", errors="replace") as f:
        d = json.load(f)
    ps = d.get("ports_series", {})
    # Only complete PortWatch weeks (Sunday week-ends on or before the last day of
    # daily data). Live arrival snapshots appended by the fleet sync are a different
    # measure, and a week still in progress reads as a collapse.
    data_end = None
    daily = os.path.join(L._repo_root(), "data/congestion/port_calls_daily.csv")
    if os.path.exists(daily):
        try:
            data_end = pd.to_datetime(pd.read_csv(daily, usecols=["date"])["date"], errors="coerce").max()
        except Exception:
            data_end = None
    # group by asset class from the key suffix (e.g. AUNCL_dry_bulk -> dry_bulk)
    from collections import defaultdict
    by_class = defaultdict(list)
    for key, port in ps.items():
        ac = key.split("_", 1)[1] if "_" in key else "unknown"
        by_class[ac].append(port["series"])
    out = {}
    for ac, series_list in by_class.items():
        frames = []
        for sl in series_list:
            if not sl:
                continue
            df = pd.DataFrame(sl)
            df["d"] = pd.to_datetime(df["d"])
            df = df[df["d"].dt.dayofweek == 6]
            if data_end is not None:
                df = df[df["d"] <= data_end]
            df = df.set_index("d")["z"].dropna()
            frames.append(df)
        if not frames:
            continue
        merged = pd.concat(frames, axis=1).mean(axis=1, skipna=True).sort_index()
        out[ac] = weekly(merged)
        _POSITIONING_RAW[ac] = merged
    return out


SENTIMENT_PATH = "data/kb_site/sentiment.json"
SENTIMENT_SEGS = ["capesize", "panamax", "supramax", "handysize", "vlcc", "suezmax",
                  "aframax", "mr_clean", "lng", "vlgc", "container"]
SENTIMENT_MIN_UNITS = 3       # minimum units over the 4-week window (current week)
SENTIMENT_WINDOW = 260        # weekly observations (~5y) for the percentile
SENTIMENT_NOTES: dict[str, str] = {}


def build_sentiment_series() -> dict[str, pd.Series]:
    """Weekly broker-sentiment percentile per segment (0-100).

    sentiment.json gives one tone (-2..+2) per segment per ISO week, with
    n_units only for the latest week. The 4-week mean of the weekly tones
    (needs >=2 observed weeks in the window; the mean is of weekly means, not
    unit-weighted, because per-week unit counts are not published) is ranked
    against its own trailing 260 observations.

    Thin-week rule for the CURRENT week: units over the 4 weeks is bounded
    below by latest-week n_units + (other observed weeks in the window, each
    >=1 unit). If that lower bound is below SENTIMENT_MIN_UNITS the current
    value is withheld (null) and the reason is recorded.
    """
    SENTIMENT_NOTES.clear()
    d = L.sentiment_composite()
    if not d or "segments" not in d:
        return {}
    latest = d.get("latest_segments", {})
    out = {}
    for seg in SENTIMENT_SEGS:
        rows = d["segments"].get(seg)
        if not rows:
            continue
        idx, vals = [], []
        for r in rows:
            if r.get("tone_now") is None:
                continue
            try:
                ts = pd.Timestamp.fromisocalendar(int(r["iy"]), int(r["iw"]), 5)
            except (ValueError, KeyError, TypeError):
                continue
            idx.append(ts)
            vals.append(float(r["tone_now"]))
        if not idx:
            continue
        raw = pd.Series(vals, index=pd.DatetimeIndex(idx)).sort_index()
        raw = raw[~raw.index.duplicated(keep="last")]
        grid = raw.reindex(pd.date_range(raw.index[0], raw.index[-1], freq="W-FRI"))
        tone4 = grid.rolling(4, min_periods=2).mean()
        pct = rolling_pct(tone4, window=SENTIMENT_WINDOW, min_periods=104)
        last_wk = grid.index[-1]
        win = grid.iloc[-4:]
        weeks_present = int(win.notna().sum())
        lat = latest.get(seg, {})
        n_latest = lat.get("n_units")
        units_min = None
        if n_latest is not None and lat.get("week") and pd.notna(grid.iloc[-1]):
            units_min = int(n_latest) + (weeks_present - 1)
        info = {
            "weeks_present_4w": weeks_present,
            "n_units_latest_week": n_latest,
            "n_units_4w_min": units_min,
            "latest_week": lat.get("week"),
            "tone_4w_mean": (round(float(tone4.iloc[-1]), 3)
                             if pd.notna(tone4.iloc[-1]) else None),
        }
        if units_min is None or units_min < SENTIMENT_MIN_UNITS:
            if last_wk in pct.index:
                pct = pct.drop(last_wk)
            SENTIMENT_NOTES[seg] = (
                f"Withheld: only {units_min if units_min is not None else 'unknown'} "
                f"broker units (lower bound) over the last 4 weeks, minimum "
                f"{SENTIMENT_MIN_UNITS}.")
            info["withheld"] = True
        _reg("broker_sentiment", seg, SENTIMENT_PATH,
             f"segments.{seg}[].tone_now (-2..+2)",
             f"4-week mean tone (>=2 weekly obs) percentile vs trailing "
             f"{SENTIMENT_WINDOW} obs, current excluded; current week requires "
             f">={SENTIMENT_MIN_UNITS} units over 4 weeks (lower bound)",
             raw=raw, **info)
        # no carry-forward: a segment with no fresh week simply has no value
        out[seg] = pct
    return out


# ---------------------------------------------------------------------------
# Pillar aggregation
# ---------------------------------------------------------------------------


def _rate_pillars(rate: pd.Series) -> pd.DataFrame:
    """Momentum + level pillars (percentiles 0-100) from a weekly rate series."""
    r4 = rolling_pct(roc(rate, 4))
    r13 = rolling_pct(roc(rate, 13))
    momentum = (r4 * 0.5 + r13 * 0.5)
    level = rolling_pct(rate)
    return pd.DataFrame({"spot_momentum": momentum, "rate_level": level})


def segment_pillar_frame(seg: str, rates: dict[str, pd.Series],
                         terms: dict[str, pd.Series],
                         assets: dict[str, pd.Series],
                         demand: dict[str, pd.Series],
                         positioning: dict[str, pd.Series],
                         sentiment: dict[str, pd.Series] | None = None) -> pd.DataFrame:
    """Full pillar DataFrame (weekly) for one segment. Missing -> NaN."""
    df = _rate_pillars(rates[seg])
    if seg in terms:
        df["term_structure"] = rolling_pct(terms[seg])
    if seg in assets:
        df["asset_values"] = rolling_pct(assets[seg])
    # supply: no history anywhere in data/ -> NaN (snapshot is reported by
    # build_health as supply_snapshot, never scored)
    flows = [c for c in DEMAND_MAP.get(seg, []) if c in demand]
    if flows:
        parts = [_month_to_weekly(demand[c], df.index) for c in flows]
        _reg("demand_flow", seg, CARGO_PATH,
             "; ".join(DEMAND_LABELS[x][0] for x in flows),
             "mean over flows of the percentile (vs own trailing 120 months, min 36) of "
             "the YoY change of the trailing 3-month sum; month-end stamped, "
             "carried forward max 8 weeks",
             flows={x: {"series": DEMAND_LABELS[x][1],
                        "last_month": demand[x].attrs.get("last_month")}
                    for x in flows},
             last_obs_month=max(demand[x].attrs.get("last_month", "") for x in flows))
        df["demand_flow"] = pd.concat(parts, axis=1).mean(axis=1, skipna=True)
    # positioning per asset class
    pos_map = {"capesize": "dry_bulk", "panamax": "dry_bulk", "supramax": "dry_bulk",
               "handysize": "dry_bulk", "vlcc": "tankers", "suezmax": "tankers",
               "aframax": "tankers", "mr_clean": "tankers", "lng": "lng"}
    pc = pos_map.get(seg)
    if pc and pc in positioning:
        # PortWatch publishes with about a week's lag: carry the last complete
        # week forward up to 2 weeks (known at the time, so no look-ahead).
        pp = rolling_pct(positioning[pc])
        df["positioning"] = pp.reindex(pp.index.union(df.index)).sort_index().ffill(limit=2).reindex(df.index)
        _reg("positioning", seg, "data/derived/port_stress_summary.json",
             f"ports_series[*_{pc}].series[].z (mean z across ports)",
             "weekly mean port-call z-score percentile vs trailing 520 weeks",
             raw=_POSITIONING_RAW.get(pc))
    if sentiment and seg in sentiment:
        s = sentiment[seg]
        df["broker_sentiment"] = s.reindex(df.index)
    return df


def _month_to_weekly(m: pd.Series, idx: pd.DatetimeIndex, limit_weeks: int = 8) -> pd.Series:
    """Carry month-end-stamped values onto the weekly index (<= limit_weeks)."""
    m = m.dropna()
    out = pd.Series(float("nan"), index=idx)
    for i, ts in enumerate(idx):
        pos = m.index.searchsorted(ts, side="right") - 1
        if pos >= 0 and (ts - m.index[pos]).days <= limit_weeks * 7:
            out.iloc[i] = m.iloc[pos]
    return out


def score_from_pillars(df: pd.DataFrame) -> pd.DataFrame:
    """Weighted score 0-100 with missing-pillar reweighting.

    Returns df with added columns 'score' and 'n_missing'.
    """
    cols = list(WEIGHTS.keys())
    w = pd.Series([WEIGHTS[c] for c in cols], index=cols)
    for c in cols:
        if c not in df.columns:
            df[c] = float("nan")
    sub = df[cols]
    num = sub.mul(w, axis=1).sum(axis=1)
    denom = sub.notna().mul(w, axis=1).sum(axis=1)
    df = df.copy()
    df["score"] = num / denom
    df["n_missing"] = sub.isna().sum(axis=1)
    return df


# ---------------------------------------------------------------------------
# Public compute entry
# ---------------------------------------------------------------------------


def compute_all_pillars() -> dict:
    """Return {segment: weekly DataFrame of pillars+score}. Also returns the
    raw series maps for meta (as-of)."""
    REGISTRY.clear()
    rates = build_rate_series()
    terms = build_term_structure_series()
    assets = build_asset_series()
    demand = build_demand_series()
    positioning = build_positioning_series()
    sentiment = build_sentiment_series()

    segments = list(rates.keys())
    frames = {}
    for seg in segments:
        df = segment_pillar_frame(seg, rates, terms, assets, demand, positioning,
                                  sentiment)
        df = score_from_pillars(df)
        frames[seg] = df

    out = {
        "frames": frames,
        "rates": rates,
        "terms": terms,
        "assets": assets,
        "demand": demand,
        "positioning": positioning,
        "sentiment": sentiment,
    }
    return out


if __name__ == "__main__":
    res = compute_all_pillars()
    for seg, df in res["frames"].items():
        last = df.dropna(subset=["score"]).iloc[-1]
        print(f"{seg:12s} score={last['score']:6.1f} missing={int(last['n_missing'])} "
              f"last={df.index[-1].date()} rows={len(df)}")
