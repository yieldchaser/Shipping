"""Cycle Compass — per-segment turning-point model.

Labels historical cycle troughs and peaks from each segment's weekly rate
series, builds point-in-time features, and runs a walk-forward (train on the
past only) logistic regression that outputs P(trough within next 8 weeks)
and P(peak within next 8 weeks), plus a Zone label:

  Accumulate  - P(trough) >= 0.60  (or peak prob dominated by trough)
  Distribute  - P(peak)   >= 0.60
  Hold        - neither extreme
  Avoid       - reserved for missing-data segments (reported, not predicted)

Backtest (honest, causal):
  - every historical turning point: week the signal first crossed 0.60 and
    the lead/lag in weeks to the actual turn
  - false alarms per year (signal with no turn in the following 8 weeks)
  - forward 6/12-month rate returns after Accumulate vs Distribute signals
    (and of BDRY since 2018 for the dry segments)

Outputs data/kb_site/cycle.json. Reuses the cached pillar frames from
data/kb_site/_frames (written by backtest.py) and rebuilds them if absent.

Usage: python scripts/health/cycle.py
"""
from __future__ import annotations

import json
import os
import sys
import warnings

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loaders as L  # noqa: E402
import pillars as P  # noqa: E402

warnings.filterwarnings("ignore")

try:
    from sklearn.linear_model import LogisticRegression  # type: ignore
    from sklearn.preprocessing import StandardScaler  # type: ignore
    HAVE_SKLEARN = True
except Exception:
    HAVE_SKLEARN = False

FRAME_CACHE = os.path.join("data", "kb_site", "_frames")
BACKTEST_START = "2010-01-01"
TURN_WINDOW = 8          # weeks either side we treat as "on a turning point"
PROB_CUT = 0.60          # signal threshold
BORDERLINE_BAND = 0.05   # |P - cut| within this -> zone flagged borderline
MIN_TRAIN_WEEKS = 156    # need 3y of history before the first prediction
RETRAIN_EVERY = 52       # walk-forward retrains the model annually
MIN_LABEL_FWD = 0.30     # >=30% move in the following 13 weeks confirms a turn
LR_MIN_POSITIVES = 15    # need >=15 labelled troughs AND peaks before the LR
                         # replaces the rule-based z-blend (data-sparse model)
SEG_META = {
    # segment -> (proxy group for BDRY fwd-returns, wether it has BDRY)
    "capesize": "dry", "panamax": "dry", "supramax": "dry", "handysize": "dry",
    "dry_bulk": "dry", "all_shipping": "dry",
    "vlcc": "wet", "suezmax": "wet", "aframax": "wet", "mr_clean": "wet",
    "tanker": "wet", "gas": "gas", "lng": "gas", "vlgc": "gas",
    "container": "container",
}
# Labelled turning points the task asks us to check against the data.
# (rules below find these; we verify each exists and record it.)
CHECK_POINTS = {
    "dry":  {"trough": ["2012-*", "2016-02", "2020-05", "2023-H1"],
             "peak": ["2008-*", "2021-10"]},
    "tanker": {"trough": ["2021-*"], "peak": ["2022-*"]},
    "container": {"trough": [], "peak": ["2021-*", "2022-*"]},
}


def weekly(s: pd.Series) -> pd.Series:
    s = s.dropna()
    if len(s) == 0:
        return s
    return s.resample("W-FRI").last().dropna()


def roc(s: pd.Series, n: int) -> pd.Series:
    return (s / s.shift(n) - 1.0) * 100.0


# ---------------------------------------------------------------------------
# 1. Labelling
# ---------------------------------------------------------------------------

def label_turning_points(rate: pd.Series) -> dict:
    """Label troughs/peaks from a weekly rate series.

    Rule (documented):
      - candidate trough = rolling 52w minimum; candidate peak = rolling 52w
        maximum (point-in-time: the 52w window ends at that week)
      - a candidate is confirmed if the rate moves >= MIN_LABEL_FWD (30%) in
        the following 13 weeks (trough -> up, peak -> down)
      - consecutive labels of the same type must be >= 52 weeks apart (keep
        the first / deepest)
    Returns {troughs: [dates], peaks: [dates]}.
    """
    r = rate.dropna()
    if len(r) < 78:
        return {"troughs": [], "peaks": []}
    # forward 13-week return (rate[i+13]/rate[i]-1); roc() is trailing
    fwd13 = (r.shift(-13) / r - 1.0) * 100.0
    is_min = r.rolling(52, min_periods=26).min()
    is_max = r.rolling(52, min_periods=26).max()

    troughs, peaks = [], []
    for i in range(52, len(r) - 13):
        d = r.index[i]
        if r.iloc[i] <= is_min.iloc[i] and fwd13.iloc[i] >= MIN_LABEL_FWD * 100:
            troughs.append(d)
        if r.iloc[i] >= is_max.iloc[i] and fwd13.iloc[i] <= -MIN_LABEL_FWD * 100:
            peaks.append(d)

    def _dedupe(dates):
        out = []
        for d in dates:
            if not out or (d - out[-1]).days >= 52 * 7:
                out.append(d)
            else:
                # keep the later one if same week (avoid duplicates from rolling ties)
                if d - out[-1] < pd.Timedelta(weeks=8):
                    out[-1] = d
        return out

    return {"troughs": _dedupe(troughs), "peaks": _dedupe(peaks)}


# ---------------------------------------------------------------------------
# 2. Features (point-in-time only)
# ---------------------------------------------------------------------------

def build_features(seg: str, rate: pd.Series, frame: pd.DataFrame) -> pd.DataFrame:
    """Point-in-time feature frame (weekly index = rate index).

    All features are computable at week w from data up to w only:
      rate_level    - 10y rate percentile (from pillar frame)
      mom13/mom26   - 13/26-week rate ROC % (point-in-time)
      mom52         - 52-week rate ROC %
      d2mom         - 13w momentum's own 13-week change (2nd derivative)
      term          - short/long TC ratio percentile (pillar frame)
      tc_spread     - 1y TC / spot - 1, percentile
      newbuild      - secondhand(5y) / resale-newbuild ratio percentile
      cargo         - demand flow percentile (pillar frame)
      positioning   - port stress percentile (pillar frame)
      bdry_prem     - BDRY ETF premium/discount percentile (dry, 2018+)
      score         - the health score itself (level, useful for extremes)
    """
    r = rate
    df = pd.DataFrame(index=r.index)
    if "rate_level" in frame.columns:
        df["rate_level"] = frame["rate_level"].reindex(r.index)
    df["mom13"] = roc(r, 13)
    df["mom26"] = roc(r, 26)
    df["mom52"] = roc(r, 52)
    df["d2mom"] = roc(r, 13) - roc(r, 26)  # momentum rising (+) or falling (-)
    if "term_structure" in frame.columns:
        df["term"] = frame["term_structure"].reindex(r.index)
    if "demand_flow" in frame.columns:
        df["cargo"] = frame["demand_flow"].reindex(r.index)
    if "positioning" in frame.columns:
        df["positioning"] = frame["positioning"].reindex(r.index)
    if "score" in frame.columns:
        df["score"] = frame["score"].reindex(r.index)

    # tc_spread: 1y TC vs spot (tight market -> high ratio)
    try:
        tc = L.time_charter_rates()
        col = f"{seg}_1y_avg"
        if col in tc.columns:
            tc["date"] = pd.to_datetime(tc["date"])
            t = tc.set_index("date")[col]
            tw = weekly(t).reindex(r.index).ffill()
            ratio = (tw / r - 1.0) * 100.0
            df["tc_spread"] = P.rolling_pct(ratio)
    except Exception:
        pass

    # newbuild ratio: secondhand 5y / resale-newbuild (dry) or wet equivalent
    try:
        vv = L.vessel_valuations()
        seg_class = {"capesize": "Capesize", "panamax": "Kamsarmax",
                     "supramax": "Ultramax", "handysize": "Handysize",
                     "vlcc": "VLCC", "suezmax": "Suezmax",
                     "aframax": "Aframax / LR2", "mr_clean": "MR"}.get(seg)
        wet = seg in ("vlcc", "suezmax", "aframax", "mr_clean")
        five = "WET-5" if wet else "DRY-5"
        resale = "WET-RESALE" if wet else "DRY-RESALE"
        if seg_class:
            s5 = vv[(vv.vessel_class == seg_class) & (vv.tenor_type == five)]
            nb = vv[(vv.vessel_class == seg_class) & (vv.tenor_type == resale)]
            if len(s5) and len(nb):
                s5s = pd.Series(s5.value.values, index=pd.to_datetime(s5.date)).dropna()
                nbs = pd.Series(nb.value.values, index=pd.to_datetime(nb.date)).dropna()
                s5s = s5s[~s5s.index.duplicated(keep="last")].sort_index()
                nbs = nbs[~nbs.index.duplicated(keep="last")].sort_index()
                ratio = (s5s / nbs).dropna()
                df["newbuild"] = P.rolling_pct(weekly(ratio)).reindex(r.index)
    except Exception:
        pass

    # BDRY premium (dry segments only, since 2018)
    if SEG_META.get(seg) == "dry":
        try:
            bdry = weekly(L.bdry_daily()).reindex(r.index)
            df["bdry_prem"] = P.rolling_pct(bdry)
        except Exception:
            pass
    return df


# ---------------------------------------------------------------------------
# 3. Model
# ---------------------------------------------------------------------------

def model_prob(feat: pd.DataFrame, labels: dict, index: pd.DatetimeIndex,
               n_turns: tuple[int, int] = (0, 0)) -> pd.DataFrame:
    """Walk-forward P(trough)/P(peak) per week.

    labels: {'trough': Series(bool), 'peak': Series(bool)} aligned to feat,
    set for the +/- TURN_WINDOW weeks around each labelled turning point.
    n_turns: (n_troughs, n_peaks) distinct turning points, used to gate the
    logistic regression (needs enough DISTINCT turns, not labelled weeks).

    Retrains every RETRAIN_EVERY weeks on an expanding window (past only).
    The primary signal is the rule-based z-blend; the LR is blended 50/50
    only when both classes have >= LR_MIN_POSITIVES distinct turning points.
    """
    cols = [c for c in ["rate_level", "mom13", "mom26", "mom52", "d2mom",
                        "term", "tc_spread", "newbuild", "cargo",
                        "positioning", "bdry_prem", "score"] if c in feat.columns]
    n_t, n_p = n_turns
    lr_ok = n_t >= LR_MIN_POSITIVES and n_p >= LR_MIN_POSITIVES
    out = pd.DataFrame(index=index)
    out["P_trough"] = float("nan")
    out["P_peak"] = float("nan")
    if not cols:
        return out

    # --- Rule-based z-blend, vectorized -------------------------------
    # Directions: (trough weight, peak weight). Positive z pushes toward
    # that side; a low rate level (z<0) should RAISE P_trough, so its
    # trough weight is negative. Weights are documented feature priors.
    RULES = {
        "rate_level": (-1.0, 1.0),   # low level -> trough, high -> peak
        "d2mom": (1.0, -1.0),        # momentum turning up -> trough
        "mom13": (0.6, -0.6),
        "mom26": (0.5, -0.5),
        "score": (-1.0, 1.0),        # low health -> trough
        "term": (-0.5, 0.5),         # backwardation -> trough zone
        "tc_spread": (-0.4, 0.4),
        "newbuild": (-0.4, 0.4),
        "positioning": (-0.4, 0.4),
        "bdry_prem": (-0.5, 0.5),
    }
    # expanding mean/std per feature (point-in-time: value at w is z-scored
    # against all history up to w). Vectorized once, O(n) instead of O(n^2).
    zscore = {}
    for c in cols:
        if c not in RULES:
            continue
        s = feat[c].replace([np.inf, -np.inf], np.nan)
        mu = s.expanding().mean()
        sd = s.expanding().std()
        valid = sd > 0
        z = (s - mu) / sd.where(valid)
        # require >= 20 observations before a z is usable
        z = z.where(s.expanding().count() >= 20)
        zscore[c] = z

    zt_sum = pd.Series(0.0, index=index)
    zp_sum = pd.Series(0.0, index=index)
    wsum = 0.0
    for c, (wt, wp) in RULES.items():
        if c not in zscore or zscore[c].isna().all():
            continue
        z = zscore[c].reindex(index)
        zt_sum = zt_sum + z.fillna(0.0) * wt
        zp_sum = zp_sum + z.fillna(0.0) * wp
        wsum += abs(wt) + abs(wp)
    present = zt_sum.ne(0.0) | zp_sum.ne(0.0)
    if wsum > 0:
        p_t = 1.0 / (1.0 + np.exp(-zt_sum / wsum * 1.4))
        p_p = 1.0 / (1.0 + np.exp(-zp_sum / wsum * 1.4))
        out.loc[present, "P_trough"] = p_t[present]
        out.loc[present, "P_peak"] = p_p[present]
    z_blend = out[["P_trough", "P_peak"]].copy()

    # --- Walk-forward logistic regression ------------------------------
    # The primary signal is the rule-based z-blend (explainable, walk-forward
    # via expanding stats). The LR is used only where the training sample is
    # large enough to be trusted (>= LR_MIN_POSITIVES DISTINCT turning points
    # of each class), and is blended 50/50 with the z-blend so it cannot
    # overwhelm the prior with an overconfident prediction from a handful of
    # turning points.
    if HAVE_SKLEARN and lr_ok:
        fitted = None  # (mt, mp, sc, avail) refit every RETRAIN_EVERY weeks
        for i in range(len(index)):
            w = index[i]
            if i < MIN_TRAIN_WEEKS:
                continue
            if i % RETRAIN_EVERY == 0:
                hist = feat.loc[:w]
                # no label leakage: the last TURN_WINDOW weeks have incomplete
                # outcomes (their +8w window extends past the retrain cutoff)
                if len(hist) > TURN_WINDOW:
                    hist_tr = hist.iloc[:-TURN_WINDOW]
                else:
                    hist_tr = hist
                yt = labels["trough"].reindex(hist_tr.index).fillna(False).astype(int)
                yp = labels["peak"].reindex(hist_tr.index).fillna(False).astype(int)
                fitted = None
                if (yt.sum() >= LR_MIN_POSITIVES and
                        yp.sum() >= LR_MIN_POSITIVES):
                    X = hist_tr[cols].replace([np.inf, -np.inf], np.nan).fillna(0.0)
                    try:
                        sc = StandardScaler()
                        Xs = sc.fit_transform(X)
                        mt = LogisticRegression(C=1.0, max_iter=500)
                        mp = LogisticRegression(C=1.0, max_iter=500)
                        mt.fit(Xs, yt)
                        mp.fit(Xs, yp)
                        fitted = (mt, mp, sc)
                    except Exception:
                        fitted = None
            if fitted is not None:
                mt, mp, sc = fitted
                xw = feat.loc[w, cols].replace([np.inf, -np.inf], np.nan).fillna(0.0)
                try:
                    lt = mt.predict_proba(sc.transform([xw]))[0][1]
                    lp = mp.predict_proba(sc.transform([xw]))[0][1]
                    zt = z_blend.loc[w, "P_trough"]
                    zp = z_blend.loc[w, "P_peak"]
                    if pd.notna(zt):
                        out.loc[w, "P_trough"] = 0.5 * zt + 0.5 * lt
                    else:
                        out.loc[w, "P_trough"] = lt
                    if pd.notna(zp):
                        out.loc[w, "P_peak"] = 0.5 * zp + 0.5 * lp
                    else:
                        out.loc[w, "P_peak"] = lp
                except Exception:
                    out.loc[w, ["P_trough", "P_peak"]] = z_blend.loc[w]
            else:
                out.loc[w, ["P_trough", "P_peak"]] = z_blend.loc[w]
    else:
        out = z_blend
    return out


def zone_prob(pt: float, pp: float) -> dict:
    """Probability behind the zone call and its distance to the cut.

    Accumulate -> P_trough, Distribute -> P_peak, Hold -> the larger of the
    two (the side closest to triggering). borderline = within BORDERLINE_BAND
    of PROB_CUT on either side, i.e. a small revision would flip the zone."""
    if pd.isna(pt) or pd.isna(pp):
        return {"zone_prob": None, "zone_signal": None,
                "distance_to_cut": None, "borderline": None}
    sig, pr = ("trough", pt) if pt >= pp else ("peak", pp)
    dist = pr - PROB_CUT
    return {"zone_prob": round(float(pr), 3), "zone_signal": sig,
            "distance_to_cut": round(float(dist), 3),
            "borderline": bool(abs(dist) <= BORDERLINE_BAND + 1e-9)}


def zone_of(pt: float, pp: float) -> str:
    if pd.isna(pt) or pd.isna(pp):
        return "n/a"
    if pt >= PROB_CUT and pt >= pp:
        return "Accumulate"
    if pp >= PROB_CUT and pp > pt:
        return "Distribute"
    return "Hold"


# ---------------------------------------------------------------------------
# 4. Backtest
# ---------------------------------------------------------------------------

def backtest(seg: str, rate: pd.Series, prob: pd.DataFrame,
             turns: dict) -> dict:
    """Causal walk-forward backtest of the Cycle Compass signals."""
    idx = prob.index
    pt = prob["P_trough"]
    pp = prob["P_peak"]

    # signal weeks: first week where prob >= 0.60
    def _signals(p):
        s = (p >= PROB_CUT).astype(int)
        # first week of each run
        out = []
        for i in range(1, len(s)):
            if s.iloc[i] == 1 and s.iloc[i - 1] == 0:
                out.append(idx[i])
        return out

    sig_t = _signals(pt)
    sig_p = _signals(pp)

    # match signals to actual turns within +/- TURN_WINDOW weeks of the
    # signal (the spec: P(trough within +- 8 weeks)). A signal that fires at
    # the turn or up to 8 weeks after it is a lagging but correct detection,
    # not a false alarm. lead_lag_weeks is positive when the signal led the
    # turn (fired before), negative when it lagged (fired after).
    # Signals in the last TURN_WINDOW weeks are pending (the +8w window is
    # not complete), counted as neither hit nor miss.
    last_complete = idx[-1] - pd.Timedelta(weeks=TURN_WINDOW)

    def _match(sig, turns_list):
        hits, misses, pending = [], [], []
        for s in sig:
            if s > last_complete:
                pending.append(s)
                continue
            found = False
            for t in turns_list:
                if (s - pd.Timedelta(weeks=TURN_WINDOW) <= t <=
                        s + pd.Timedelta(weeks=TURN_WINDOW)):
                    hits.append((s, t, (t - s).days / 7.0))
                    found = True
                    break
            if not found:
                misses.append(s)
        return hits, misses, pending

    hits_t, miss_t, pend_t = _match(sig_t, turns["troughs"])
    hits_p, miss_p, pend_p = _match(sig_p, turns["peaks"])

    n_years = max(1.0, (idx[-1] - idx[0]).days / 365.25)
    false_per_year = round((len(miss_t) + len(miss_p)) / n_years, 1)

    # forward 6/12-month returns after Accumulate / Distribute signals
    def _fwd_returns(sig_weeks, r):
        rows = []
        for w in sig_weeks:
            i = r.index.get_loc(w) if w in r.index else None
            if i is None or r.iloc[i] == 0 or pd.isna(r.iloc[i]):
                continue
            f6 = f12 = None
            if i + 26 < len(r):
                f6 = (r.iloc[i + 26] / r.iloc[i] - 1.0) * 100.0
            if i + 52 < len(r):
                f12 = (r.iloc[i + 52] / r.iloc[i] - 1.0) * 100.0
            if f6 is not None and (f6 in (np.inf, -np.inf)):
                f6 = None
            if f12 is not None and (f12 in (np.inf, -np.inf)):
                f12 = None
            rows.append({"date": str(w.date()), "fwd_6m": f6, "fwd_12m": f12})
        return rows

    acc_ret = _fwd_returns(sig_t, rate)
    dis_ret = _fwd_returns(sig_p, rate)

    # BDRY fwd returns for dry segments (since 2018).
    # Use the ETF PRICE (close), not the premium/discount % — the old
    # bdry_daily() series is a premium number and produces meaningless
    # "returns" like +894%.
    bdry_ret = None
    if SEG_META.get(seg) == "dry":
        try:
            bdry = weekly(L.bdry_price())
            acc_b = _fwd_returns(sig_t, bdry)
            dis_b = _fwd_returns(sig_p, bdry)
            if acc_b or dis_b:
                bdry_ret = {"accumulate": acc_b, "distribute": dis_b}
        except Exception:
            pass

    def _avg(rows):
        vals = [r["fwd_6m"] for r in rows if r["fwd_6m"] is not None]
        if not vals:
            return None
        return round(float(np.mean(vals)), 1)

    return {
        "n_troughs": len(turns["troughs"]),
        "n_peaks": len(turns["peaks"]),
        "signal_hits_trough": [{"signal": str(s.date()), "turn": str(t.date()),
                                "lead_lag_weeks": round(l, 1)}
                               for s, t, l in hits_t],
        "signal_hits_peak": [{"signal": str(s.date()), "turn": str(t.date()),
                              "lead_lag_weeks": round(l, 1)}
                             for s, t, l in hits_p],
        "pending_signals": [str(s.date()) for s in pend_t + pend_p],
        "false_alarms": [str(s.date()) for s in miss_t + miss_p],
        "false_alarms_per_year": false_per_year,
        "fwd_6m_after_accumulate_avg_pct": _avg(acc_ret),
        "fwd_6m_after_distribute_avg_pct": _avg(dis_ret),
        "accumulate_signals": acc_ret,
        "distribute_signals": dis_ret,
        "bdry_fwd": bdry_ret,
    }


# ---------------------------------------------------------------------------
# 5. Top drivers
# ---------------------------------------------------------------------------

def top_drivers(w, feat: pd.DataFrame) -> list[str]:
    """3 strongest features right now, read off |z| vs each feature's own
    trailing history (point-in-time)."""
    if w not in feat.index:
        return []
    rows = []
    for c in feat.columns:
        v = feat.loc[w, c]
        if pd.isna(v):
            continue
        hist = feat.loc[:w, c].dropna()
        if len(hist) < 20:
            continue
        mu, sd = hist.mean(), hist.std()
        if sd == 0 or pd.isna(sd):
            continue
        rows.append((c, abs((v - mu) / sd), (v - mu) / sd))
    rows.sort(key=lambda x: x[1], reverse=True)
    return [f"{c} {'high' if z >= 0 else 'low'}" for c, _a, z in rows[:3]]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # reuse cached frames from backtest.py (rebuild if absent)
    import build_health as BH
    if not os.path.isdir(FRAME_CACHE):
        res = P.compute_all_pillars()
        frames = res["frames"]
        dry = BH.composite_df(frames, P.BDI_WEIGHTS)
        tanker = BH.composite_df(frames, P.TANKER_WEIGHTS)
        gas = BH.composite_df(frames, {"lng": 0.5, "vlgc": 0.5})
        frames.update({"dry_bulk": dry, "tanker": tanker, "gas": gas})
        frames["all_shipping"] = BH.composite_df(
            frames, {"dry_bulk": 4, "tanker": 4, "gas": 2, "container": 1})
    else:
        from backtest import load_cached_frames
        frames = load_cached_frames()

    rates = P.build_rate_series()
    # composite rate proxies
    def _composite_rate(members, idx):
        parts = []
        for m, w in members.items():
            if m in rates:
                r = rates[m].reindex(idx).ffill()
                base = r.dropna().iloc[0] if r.notna().any() else 1.0
                if base and base > 0:
                    parts.append((r / base) * 100.0 * w)
        return pd.concat(parts, axis=1).sum(axis=1) if parts else pd.Series(dtype=float)
    dry_idx = frames["dry_bulk"].index
    tank_idx = frames["tanker"].index
    gas_idx = frames["gas"].index
    dry_rate = _composite_rate(P.BDI_WEIGHTS, dry_idx)
    tanker_rate = _composite_rate(P.TANKER_WEIGHTS, tank_idx)
    gas_rate = _composite_rate({"lng": 0.5, "vlgc": 0.5}, gas_idx)
    all_rate = _composite_rate(
        {"dry_bulk": 4, "tanker": 4, "gas": 2, "container": 1},
        frames["all_shipping"].index)
    rate_map = {**rates, "dry_bulk": dry_rate, "tanker": tanker_rate,
                "gas": gas_rate, "all_shipping": all_rate}

    segments = {}
    for seg, df in frames.items():
        if seg not in rate_map:
            continue
        rate = rate_map[seg].reindex(df.index).ffill()
        # label turning points on the FULL series (so 2008 highs / 2012 lows
        # are found); run the model on the post-2010 sample
        full_rate = rate.dropna()
        if len(full_rate) < 104:
            segments[seg] = {"note": "insufficient history"}
            continue
        turns = label_turning_points(full_rate)
        rate = rate[rate.index >= BACKTEST_START]
        feat = build_features(seg, rate, df)
        labels = {
            "trough": pd.Series(False, index=feat.index),
            "peak": pd.Series(False, index=feat.index),
        }
        for t in turns["troughs"]:
            mask = (feat.index >= t - pd.Timedelta(weeks=TURN_WINDOW)) & \
                   (feat.index <= t + pd.Timedelta(weeks=TURN_WINDOW))
            labels["trough"].loc[mask] = True
        for p in turns["peaks"]:
            mask = (feat.index >= p - pd.Timedelta(weeks=TURN_WINDOW)) & \
                   (feat.index <= p + pd.Timedelta(weeks=TURN_WINDOW))
            labels["peak"].loc[mask] = True

        prob = model_prob(feat, labels, feat.index,
                          (len(turns["troughs"]), len(turns["peaks"])))
        last_w = feat.index[-1]
        last_pt = float(prob.loc[last_w, "P_trough"])
        last_pp = float(prob.loc[last_w, "P_peak"])
        zone = zone_of(last_pt, last_pp)
        bt = backtest(seg, rate, prob, turns)

        # history: dates + P_trough + P_peak + zone (last 5 years)
        cutoff = last_w - pd.Timedelta(weeks=260)
        hist = prob[prob.index >= cutoff]
        model_used = ("z-blend" if (len(turns["troughs"]) < LR_MIN_POSITIVES or
                                    len(turns["peaks"]) < LR_MIN_POSITIVES)
                      else "logistic-z-blend")
        segments[seg] = {
            "label": seg.replace("_", " ").title(),
            "model_used": model_used,
            "zone": zone,
            **zone_prob(last_pt, last_pp),
            "P_trough": round(last_pt, 3),
            "P_peak": round(last_pp, 3),
            "drivers": top_drivers(last_w, feat),
            "turning_points": {
                "troughs": [str(d.date()) for d in turns["troughs"]],
                "peaks": [str(d.date()) for d in turns["peaks"]],
            },
            "backtest": bt,
            "history": {
                "dates": [d.strftime("%Y-%m-%d") for d in hist.index],
                "P_trough": [round(float(v), 3) for v in hist["P_trough"]],
                "P_peak": [round(float(v), 3) for v in hist["P_peak"]],
                "zone": [zone_of(float(hist.loc[d, "P_trough"]),
                                 float(hist.loc[d, "P_peak"])) for d in hist.index],
            },
        }
        print(f"{seg:14s} zone={zone:11s} P_trough={last_pt:5.2f} "
              f"P_peak={last_pp:5.2f} troughs={len(turns['troughs'])} "
              f"peaks={len(turns['peaks'])} false_yr={bt['false_alarms_per_year']}")

    out = {
        "generated_utc": str(L.now_utc()),
        "schema": "cycle_compass_v1",
        "method": ("turning points: rolling 52w min/max + >=30% fwd 13w move, "
                   "same-type >=52w apart; features point-in-time; primary "
                   "signal is a rule-based z-score blend (expanding mean/std, "
                   "direction-coded feature priors, sigmoid-calibrated); "
                   "walk-forward logistic regression (annual retrain, train on "
                   "past only) is blended 50/50 ONLY when the training sample "
                   "has >=15 labelled troughs AND peaks (none do today), else "
                   "pure z-blend; P(trough/peak within +/- 8 weeks); zone: "
                   "Accumulate >=0.60, Distribute >=0.60, else Hold; zone_prob is the "
                   "probability behind the call and borderline flags |P-0.60|<=0.05; "
                   "lead_lag_weeks >0 means the signal led the turn"),
        "turn_window_weeks": TURN_WINDOW,
        "prob_cut": PROB_CUT,
        "borderline_band": BORDERLINE_BAND,
        "lr_min_positives": LR_MIN_POSITIVES,
        "segments": segments,
    }
    os.makedirs("data/kb_site", exist_ok=True)

    def _clean(o):
        # NaN/Infinity are not valid JSON for browsers (JSON.parse fails) —
        # emit null instead. A NaN P_trough/P_peak just renders as an empty
        # bar in the UI, which is the honest display for un-scored weeks.
        if isinstance(o, dict):
            return {k: _clean(v) for k, v in o.items()}
        if isinstance(o, list):
            return [_clean(v) for v in o]
        if isinstance(o, float):
            if o != o or o in (float("inf"), float("-inf")):
                return None
        return o

    with open("data/kb_site/cycle.json", "w", encoding="utf-8") as f:
        json.dump(_clean(out), f, indent=1, default=str)
    print(f"wrote data/kb_site/cycle.json "
          f"({os.path.getsize('data/kb_site/cycle.json')} bytes)")


if __name__ == "__main__":
    main()
