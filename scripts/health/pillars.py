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
  supply           orderbook % of fleet (current snapshot only -> n/a today)
  demand_flow      commodity flow momentum percentile (monthly cargo data)
  broker_sentiment broker outlook composite (n/a until sentiment.json exists)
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
    return out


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
    out = {}
    for seg, (cls, tenor) in classes.items():
        sub = vv[(vv.vessel_class == cls) & (vv.tenor_type == tenor)].dropna()
        if len(sub) == 0:
            continue
        s = pd.Series(sub["value"].values, index=pd.DatetimeIndex(sub["date"]))
        s = s[~s.index.duplicated(keep="last")].sort_index()
        out[seg] = weekly(s)
    return out


def build_demand_series() -> dict[str, pd.Series]:
    """Monthly commodity flow (Mt) per flow type, weekly-resampled (ffill).

    Sources (verified in data/cargo/cargo_frontend_summary.json):
      iron_ore : brazil_exports.monthly_raw['Iron Ore']
      coal     : newcastle_coal.monthly_raw (dict of YYYY-MM -> Mt)
      crude    : brazil_exports.monthly_raw['Crude Oil']
      grain    : brazil Soybeans + Corn monthly
    """
    path = os.path.join(L._repo_root(), "data/cargo/cargo_frontend_summary.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8", errors="replace") as f:
        d = json.load(f)

    def _monthly_dict(obj, key):
        try:
            return obj[key]["monthly_raw"]
        except (KeyError, TypeError):
            return None

    def _to_series(mdict):
        if not mdict:
            return pd.Series(dtype=float)
        idx, vals = [], []
        for ym, v in mdict.items():
            if v is None:
                continue
            try:
                ts = pd.Timestamp(ym + "-01")
            except ValueError:
                continue
            idx.append(ts)
            vals.append(float(v))
        s = pd.Series(vals, index=pd.DatetimeIndex(idx))
        return s.sort_index()

    brazil = d.get("brazil_exports", {})
    newcastle = d.get("newcastle_coal", {})

    out = {}
    io = _to_series(_monthly_dict(brazil, "Iron Ore"))
    if len(io):
        out["iron_ore"] = weekly(io.resample("MS").sum())
    coal = _to_series(_monthly_dict(newcastle, "monthly_raw")) if newcastle.get("monthly_raw") else pd.Series(dtype=float)
    if len(coal):
        out["coal"] = weekly(coal.resample("MS").sum())
    crude = _to_series(_monthly_dict(brazil, "Crude Oil"))
    if len(crude):
        out["crude"] = weekly(crude.resample("MS").sum())
    brazil_monthly = brazil.get("monthly_raw", {})
    soy = _to_series(brazil_monthly.get("Soybeans")) if isinstance(brazil_monthly, dict) else pd.Series(dtype=float)
    corn = _to_series(brazil_monthly.get("Corn")) if isinstance(brazil_monthly, dict) else pd.Series(dtype=float)
    if len(soy) and len(corn):
        grain = soy.add(corn, fill_value=0.0)
        out["grain"] = weekly(grain.resample("MS").sum())
    return out


def build_positioning_series() -> dict[str, pd.Series]:
    """Weekly average port-stress z-score per asset class (dry/tankers/lng)."""
    path = os.path.join(L._repo_root(), "data/derived/port_stress_summary.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8", errors="replace") as f:
        d = json.load(f)
    ps = d.get("ports_series", {})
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
            df = df.set_index("d")["z"].dropna()
            frames.append(df)
        if not frames:
            continue
        merged = pd.concat(frames, axis=1).mean(axis=1, skipna=True).sort_index()
        out[ac] = weekly(merged)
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
                         positioning: dict[str, pd.Series]) -> pd.DataFrame:
    """Full pillar DataFrame (weekly) for one segment. Missing -> NaN."""
    df = _rate_pillars(rates[seg])
    if seg in terms:
        df["term_structure"] = rolling_pct(terms[seg])
    if seg in assets:
        df["asset_values"] = rolling_pct(assets[seg])
    # supply: no history -> NaN (reported separately from current snapshot)
    # demand flow per segment
    demand_map = {
        "capesize": ["iron_ore", "coal", "grain"],
        "panamax": ["iron_ore", "coal", "grain"],
        "supramax": ["coal", "grain"],
        "handysize": ["grain"],
        "vlcc": ["crude"],
        "suezmax": ["crude"],
        "aframax": ["crude"],
        "mr_clean": ["crude"],
        "lng": [],
        "vlgc": [],
        "container": [],
    }
    flow_cols = [c for c in demand_map.get(seg, []) if c in demand]
    if flow_cols:
        parts = []
        for c in flow_cols:
            s = demand[c]
            # 12-month ROC percentile on the monthly (weekly-ffilled) flow
            parts.append(rolling_pct(roc(s, 52), window=520, min_periods=104))
        if parts:
            df["demand_flow"] = pd.concat(parts, axis=1).mean(axis=1)
    # positioning per asset class
    pos_map = {"capesize": "dry_bulk", "panamax": "dry_bulk", "supramax": "dry_bulk",
               "handysize": "dry_bulk", "vlcc": "tankers", "suezmax": "tankers",
               "aframax": "tankers", "mr_clean": "tankers", "lng": "lng"}
    pc = pos_map.get(seg)
    if pc and pc in positioning:
        df["positioning"] = rolling_pct(positioning[pc])
    # broker_sentiment added later by build_health when sentiment.json exists
    return df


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
    rates = build_rate_series()
    terms = build_term_structure_series()
    assets = build_asset_series()
    demand = build_demand_series()
    positioning = build_positioning_series()

    segments = list(rates.keys())
    frames = {}
    for seg in segments:
        df = segment_pillar_frame(seg, rates, terms, assets, demand, positioning)
        df = score_from_pillars(df)
        frames[seg] = df

    out = {
        "frames": frames,
        "rates": rates,
        "terms": terms,
        "assets": assets,
        "demand": demand,
        "positioning": positioning,
    }
    return out


if __name__ == "__main__":
    res = compute_all_pillars()
    for seg, df in res["frames"].items():
        last = df.dropna(subset=["score"]).iloc[-1]
        print(f"{seg:12s} score={last['score']:6.1f} missing={int(last['n_missing'])} "
              f"last={df.index[-1].date()} rows={len(df)}")
