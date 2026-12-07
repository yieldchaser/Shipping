"""Cycle Score (0-100): the single authoritative cycle gauge (spec 7.5).

Hard Quantitative Score (90%): Rate Level 15, Spot Momentum 12.5, Term
Structure & Basis 12.5, Asset Values 15, Fleet Supply 15, Demand &
Restocking 12.5, Positioning 7.5 -- each pillar a percentile vs its own
trailing history (scripts/health/pillars.py). Missing pillars are dropped and
the remaining weights rescaled to 100%.
Pure Qualitative Score (10%): percentile of the broker consensus 8-week
average (scripts/intel/pulse.py, -5..+5 desk-adjusted) vs its own trailing
260 weeks (current excluded, 104-week minimum), withheld when the last four
weeks carry fewer than 3 statements.
Divergence = Qualitative - Hard. It never includes itself.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from scripts.intel import phase as PH
from scripts.intel.common import (
    HARD_WEIGHTS, PILLAR_LABEL, QUAL_WEIGHT, SECTORS, SEG_LABEL, ZONES, ordinal, r,
    series_list, signed, zone_of,
)

COMPOSITE_W = {
    "dry_bulk": {"capesize": 0.40, "panamax": 0.30, "supramax": 0.20, "handysize": 0.10},
    "tanker": {"vlcc": 0.30, "suezmax": 0.25, "aframax": 0.25, "mr_clean": 0.20},
    "gas": {"lng": 0.5, "vlgc": 0.5},
    "container": {"container": 1.0},
}



def _good_quotes(q):
    """Quotes worth showing: commentary, not a fragment or a list of rates."""
    t = q.quote.astype(str)
    words = t.str.split().str.len()
    digits = t.str.count(r"[0-9]") / t.str.len().clip(lower=1)
    ok = (words >= 8) & (digits < 0.08)
    return q[ok] if ok.any() else q


def _cap(t):
    t = str(t).strip()
    return t[:1].upper() + t[1:] if t else t

def _fwd(rate: pd.Series, idx: pd.DatetimeIndex, weeks: int) -> pd.Series:
    """Benchmark % change from each week in idx to `weeks` later (NaN past the end)."""
    rt = rate.dropna()
    rt = rt[rt > 0]
    if rt.empty:
        return pd.Series(np.nan, index=idx)
    base = rt.reindex(rt.index.union(idx)).sort_index().ffill(limit=2).reindex(idx)
    tgt_idx = idx + pd.Timedelta(weeks=weeks)
    tgt = rt.reindex(rt.index.union(tgt_idx)).sort_index().ffill(limit=2).reindex(tgt_idx)
    tgt.index = idx
    out = (tgt / base - 1) * 100
    out[tgt_idx > rt.index[-1]] = np.nan
    return out


def zone_returns(seg: str, df: pd.DataFrame, rates: dict) -> dict:
    """What the benchmark did 13/26/52 weeks after weeks spent in each zone.

    Scores use trailing percentiles only, so this is an out-of-sample read of
    "what happened next when the market looked like this". Sector composites
    average their member segments' forward moves.
    """
    members = list(COMPOSITE_W[seg]) if seg in COMPOSITE_W else [seg]
    members = [m for m in members if m in rates]
    if not members:
        return {}
    s = df["score"].dropna()
    fw = {}
    for h in (13, 26, 52):
        cols = [_fwd(rates[m], s.index, h) for m in members]
        fw[h] = pd.concat(cols, axis=1).mean(axis=1, skipna=True)
    zones = s.map(lambda v: zone_of(v)["name"])
    out = {}
    for z in ("Distress", "Soft", "Neutral", "Firm", "Overheated"):
        m = zones == z
        row = {"weeks": int(m.sum())}
        for h in (13, 26, 52):
            v = fw[h][m].dropna()
            row[f"fwd_{h}w"] = r(float(v.mean()), 1) if len(v) >= 8 else None
            row[f"med_{h}w"] = r(float(v.median()), 1) if len(v) >= 8 else None
            row[f"up_{h}w"] = r(float((v > 0).mean() * 100), 0) if len(v) >= 8 else None
            row[f"n_{h}w"] = int(len(v))
        out[z] = row
    return out


def _fwd_members(seg: str, idx: pd.DatetimeIndex, rates: dict, h: int) -> pd.Series:
    members = [m for m in (COMPOSITE_W[seg] if seg in COMPOSITE_W else [seg]) if m in rates]
    if not members:
        return pd.Series(np.nan, index=idx)
    return pd.concat([_fwd(rates[m], idx, h) for m in members], axis=1).mean(axis=1, skipna=True)


def _episodes(ts: pd.DatetimeIndex, gap_weeks: int = 13) -> int:
    """Number of distinct market episodes in a set of weeks (runs split by > gap)."""
    if len(ts) == 0:
        return 0
    t = ts.sort_values()
    return int(1 + (pd.Series(t).diff().dt.days > gap_weeks * 7).sum())


def _dist(v: pd.Series) -> dict:
    v = v.dropna()
    if len(v) < 8:
        return {"n": int(len(v))}
    return {"n": int(len(v)), "mean": r(float(v.mean()), 1), "median": r(float(v.median()), 1),
            "p25": r(float(v.quantile(0.25)), 1), "p75": r(float(v.quantile(0.75)), 1),
            "up": r(float((v > 0).mean() * 100), 0)}


def state_outlook(seg: str, df: pd.DataFrame, rates: dict, k: int = 60) -> dict:
    """Quant read of 'what happens next from here', from three independent
    conditionings of the same forward-return question (13/26/52 weeks):

    * neighbours: the k historical weeks whose full pillar mix was closest to
      this week's (Euclidean on percentiles, pillars present now and with >= 5y
      history); weeks in the last 52 are excluded so outcomes are known.
    * zone x momentum: weeks in the same zone with momentum on the same side
      of 50 (rising vs falling market).
    * unconditional: every week, as the base rate to beat.

    Percentiles are trailing (no look-ahead), so these are out-of-sample.
    """
    s = df["score"].dropna()
    if len(s) < 260:
        return {}
    fw = {h: _fwd_members(seg, s.index, rates, h) for h in (13, 26, 52)}
    if all(fw[h].notna().sum() < 50 for h in fw):
        return {}
    last = df.loc[s.index[-1]]
    cols = [c for c in HARD_WEIGHTS if c in df and not math.isnan(last.get(c, np.nan))
            and df[c].notna().sum() >= 260]
    out = {"pillars_used": [PILLAR_LABEL[c] for c in cols]}
    cutoff = s.index[-1] - pd.Timedelta(weeks=52)
    # neighbours
    if len(cols) >= 2:
        X = df.loc[s.index, cols]
        hist = X[(X.index <= cutoff)].dropna()
        d = np.sqrt(((hist - last[cols].astype(float)) ** 2).sum(axis=1) / len(cols))
        nn = d.nsmallest(min(k, len(d))).index
        out["neighbours"] = {"k": int(len(nn)), "episodes": _episodes(nn), "avg_distance": r(float(d[nn].mean()), 1),
                             "first": nn.min().strftime("%Y-%m-%d"), "last": nn.max().strftime("%Y-%m-%d"),
                             **{f"{h}w": _dist(fw[h].reindex(nn)) for h in (13, 26, 52)}}
    # zone x momentum
    z = zone_of(float(s.iloc[-1]))["name"]
    zs = s.map(lambda v: zone_of(v)["name"])
    if "spot_momentum" in df and not math.isnan(last.get("spot_momentum", np.nan)):
        up = last["spot_momentum"] >= 50
        mom = df.loc[s.index, "spot_momentum"]
        m = (zs == z) & ((mom >= 50) if up else (mom < 50))
        out["zone_momentum"] = {"zone": z, "momentum": "rising" if up else "falling",
                                "weeks": int(m.sum()), "episodes": _episodes(s.index[m]),
                                **{f"{h}w": _dist(fw[h][m]) for h in (13, 26, 52)}}
    out["base"] = {f"{h}w": _dist(fw[h]) for h in (13, 26, 52)}
    return out


def rolling_pct(s: pd.Series, window=260, min_periods=104) -> pd.Series:
    vals = s.values
    out = np.full(len(vals), np.nan)
    for i in range(len(vals)):
        v = vals[i]
        if math.isnan(v):
            continue
        h = vals[max(0, i - window):i]
        h = h[~np.isnan(h)]
        if len(h) >= min_periods:
            out[i] = (h < v).mean() * 100 + (h == v).mean() * 50
    return pd.Series(out, index=s.index)


def qual_pillar(fr: pd.DataFrame) -> pd.Series:
    ma8 = fr["spot_ma8"]
    pct = rolling_pct(ma8)
    n4 = fr["n_stmts"].fillna(0).rolling(4, min_periods=1).sum()
    return pct.where(n4 >= 3)


def score_frame(pfr: pd.DataFrame, qual: pd.Series | None) -> pd.DataFrame:
    df = pfr.copy()
    for c in HARD_WEIGHTS:
        if c not in df:
            df[c] = np.nan
    w = pd.Series(HARD_WEIGHTS)
    sub = df[list(HARD_WEIGHTS)]
    den = sub.notna().mul(w, axis=1).sum(axis=1)
    df["hard"] = sub.mul(w, axis=1).sum(axis=1) / den.replace(0, np.nan)
    df["qual"] = qual.reindex(df.index) if qual is not None else np.nan
    q = df["qual"]
    df["score"] = np.where(q.notna(), df["hard"] * 0.9 + q * QUAL_WEIGHT, df["hard"])
    df["divergence"] = q - df["hard"]
    df["n_hard"] = sub.notna().sum(axis=1)
    return df


def attribution(label: str, score: float, zone: str, pillars: dict, peak_risk: bool) -> str:
    av = [(k, v) for k, v in pillars.items() if v is not None]
    if not av:
        return f"{label}: no scored pillars this week."
    hi = sorted([x for x in av if x[1] >= 55], key=lambda x: -x[1])[:3]
    lo = sorted([x for x in av if x[1] < 45], key=lambda x: x[1])[:2]
    head = f"{label}: {round(score)} / 100 — {zone}{' (peak risk)' if peak_risk else ''}."
    parts = []
    if hi:
        parts.append("Supported by " + _join([f"{PILLAR_LABEL[k]} ({ordinal(min(99, max(1, v)))} pct)" for k, v in hi]))
    if lo:
        parts.append(("offset by " if parts else "Held back by ") + _join([f"{PILLAR_LABEL[k]} ({ordinal(min(99, max(1, v)))} pct)" for k, v in lo]))
    return head + (" " + "; ".join(parts) + "." if parts else "")


def _join(xs):
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def divergence_run(tone4: pd.Series, mom13: pd.Series) -> int:
    """Consecutive weeks (ending now) where tone and 13w rate momentum disagree."""
    n = 0
    for t, m in zip(tone4.values[::-1], mom13.values[::-1]):
        if math.isnan(t) or math.isnan(m):
            break
        if (t >= 0.5 and m <= -0.05) or (t <= -0.5 and m >= 0.05):
            n += 1
        else:
            break
    return n


def analogues(seg: str, df: pd.DataFrame, rate: pd.Series, units: pd.DataFrame, k=3) -> list:
    cols = [c for c in HARD_WEIGHTS if c in df and not math.isnan(df[c].iloc[-1])
            and df[c].iloc[:-52].notna().sum() >= 260]
    if len(cols) < 2:
        return []
    cur = df[cols].iloc[-1]
    hist = df[cols].iloc[:-52].dropna()
    if len(hist) < 104:
        return []
    d = np.sqrt(((hist - cur) ** 2).mean(axis=1))
    picks = []
    for ts in d.sort_values().index:
        if all(abs((ts - p).days) > 26 * 7 for p in picks):
            picks.append(ts)
        if len(picks) == k:
            break
    out = []
    rs = rate.dropna()
    for ts in picks:
        i = rs.index.searchsorted(ts)
        if i >= len(rs):
            continue
        base = rs.iloc[i]
        fw = {}
        for h in (4, 12, 26):
            fw[f"{h}w"] = r((rs.iloc[i + h] / base - 1) * 100, 1) if i + h < len(rs) else None
        q = units[(units.seg == seg) & (units.week.between(ts - pd.Timedelta(weeks=3), ts + pd.Timedelta(weeks=3)))
                  & units.quote.notna()]
        quote = None
        if len(q):
            q = _good_quotes(q)
            qq = q.loc[q.spot.abs().sort_values(ascending=False).index[0]]
            quote = {"desk": qq.desk, "date": qq.published.strftime("%Y-%m-%d"), "text": _cap(qq.quote),
                     "spot": r(qq.spot, 0)}
        out.append({"week": ts.strftime("%Y-%m-%d"), "distance": r(float(d.loc[ts]), 1),
                    "pillars_compared": [PILLAR_LABEL[c] for c in cols],
                    "score_then": r(df.loc[ts, "score"], 1) if "score" in df else None,
                    "fwd_rate_pct": fw, "quote": quote})
    return out


PLAYBOOK = {
    "Overheated": [
        ("Chartering", "Favour period cover over spot; lock in rates while the curve pays for it."),
        ("Assets", "Sales of older tonnage typically capture the best prices in this zone; avoid adding prompt resales."),
        ("Hedging", "Sell forward FFA cover against open days; historically the next 12 weeks skew lower from here."),
    ],
    "Firm": [
        ("Chartering", "Stay spot-exposed but ladder some period cover; trail stops on long exposure."),
        ("Assets", "Hold quality tonnage; be selective on purchases priced off peak earnings."),
        ("Hedging", "Partial hedges on rallies; watch for broker tone rolling over before rates do."),
    ],
    "Neutral": [
        ("Chartering", "No strong edge: match cover to the book; prefer optionality."),
        ("Assets", "Selective: buy only where asset prices lag earnings."),
        ("Hedging", "Light hedge ratio; wait for a zone change."),
    ],
    "Soft": [
        ("Chartering", "Keep tonnage spot or short; avoid long period at depressed levels."),
        ("Assets", "Start building a buy list; prices tend to lag the turn."),
        ("Hedging", "Reduce short paper; look for tone turning up from the trough."),
    ],
    "Distress": [
        ("Chartering", "Avoid locking in long cover at trough rates."),
        ("Assets", "Historically the best time to buy modern tonnage; demolition limits supply."),
        ("Hedging", "Close shorts; consider buying forward cover cheaply."),
    ],
}


def build(pill: dict, frames: dict, rates: dict, units: pd.DataFrame, alerts: dict, cyc: dict) -> dict:
    pframes = pill["frames"]
    segs_out, scored = {}, {}
    for seg, pfr in pframes.items():
        pfr = pfr.drop(columns=[c for c in ("broker_sentiment", "score", "n_missing") if c in pfr])
        q = qual_pillar(frames[seg]) if seg in frames else None
        if q is not None:
            q = q.reindex(pfr.index, method="ffill", limit=1)
        df = score_frame(pfr, q)
        df = df[df.index >= "1999-01-01"]
        scored[seg] = df
    # sector composites (member scores, reweighted when missing)
    for sec, w in COMPOSITE_W.items():
        mem = [s for s in w if s in scored]
        if not mem:
            continue
        idx = scored[mem[0]].index
        for s in mem[1:]:
            idx = idx.union(scored[s].index)
        cols = {}
        for c in ("score", "hard", "qual") + tuple(HARD_WEIGHTS):
            num = pd.Series(0.0, index=idx)
            den = pd.Series(0.0, index=idx)
            for s in mem:
                v = scored[s][c].reindex(idx) if c in scored[s] else pd.Series(np.nan, index=idx)
                num += v.fillna(0) * w[s]
                den += v.notna() * w[s]
            cols[c] = num / den.replace(0, np.nan)
        cdf = pd.DataFrame(cols)
        cdf["divergence"] = cdf["qual"] - cdf["hard"]
        scored[sec] = cdf

    al = alerts.get("alerts", []) if alerts else []
    for seg, df in scored.items():
        df = df[df["score"].notna()]
        if df.empty:
            continue
        last = df.iloc[-1]
        sc = float(last["score"])
        z = zone_of(sc)
        pillars = {k: (r(last[k], 1) if k in df and not math.isnan(last[k]) else None)
                   for k in HARD_WEIGHTS}
        pillars["broker_sentiment"] = r(last["qual"], 1) if not math.isnan(last["qual"]) else None
        # divergence run vs 13w rate momentum
        run = 0
        if seg in frames and seg in rates:
            fr = frames[seg]
            rt = rates[seg].dropna()
            mom = (rt / rt.shift(13) - 1).reindex(fr.index, method="ffill", limit=1)
            run = divergence_run(fr["spot_ma4"], mom)
        segs_in = SECTORS.get(seg, [seg])
        peak_words = any(a["type"].startswith("wording_shift") and a["segment"] in segs_in and "peak" in a["title"]
                         for a in al)
        peak_risk = bool(z["name"] in ("Firm", "Overheated") and (run >= 3 or peak_words)
                         and (pillars.get("spot_momentum") or 100) < 50)
        trough_watch = bool(z["name"] in ("Distress", "Soft"))
        hist = df.iloc[-520:]
        c = (cyc or {}).get("segments", {}).get(seg, {})
        trail = df.iloc[-8:]
        segs_out[seg] = {
            "label": SEG_LABEL.get(seg, seg),
            "week": df.index[-1].strftime("%Y-%m-%d"),
            "score": r(sc, 1), "hard": r(last["hard"], 1),
            "qual": r(last["qual"], 1) if not math.isnan(last["qual"]) else None,
            "divergence": r(last["divergence"], 1) if not math.isnan(last["divergence"]) else None,
            "zone": z["name"], "bias": z["bias"], "color": z["color"],
            "peak_risk": peak_risk, "trough_watch": trough_watch,
            "divergence_weeks": run,
            "chg_4w": r(sc - float(df["score"].iloc[-5]), 1) if len(df) >= 5 else None,
            "pillars": pillars,
            "pillars_active": sum(1 for v in pillars.values() if v is not None),
            "pillars_total": len(pillars),
            "attribution": attribution(SEG_LABEL.get(seg, seg), sc, z["name"],
                                       {k: v for k, v in pillars.items()}, peak_risk),
            "p_peak": r(c.get("P_peak"), 3), "p_trough": r(c.get("P_trough"), 3),
            "compass_trail": [{"week": i.strftime("%Y-%m-%d"),
                               "level": r(row.get("rate_level"), 1), "momentum": r(row.get("spot_momentum"), 1),
                               "score": r(row["score"], 1)} for i, row in trail.iterrows()],
            "history": {"weeks": [i.strftime("%Y-%m-%d") for i in hist.index],
                        "score": series_list(hist["score"], 1), "hard": series_list(hist["hard"], 1),
                        "qual": series_list(hist["qual"], 1)},
            "analogues": analogues(seg, df, rates[seg], units) if seg in rates else [],
            "playbook": [{"area": a, "text": t} for a, t in PLAYBOOK[z["name"]]],
            "regimes": regimes(seg, df, rates.get(seg), units),
            "zone_returns": zone_returns(seg, df, rates),
            "outlook": state_outlook(seg, df, rates),
            "phase": PH.summary(seg, scored, rates),
        }
        # One stance everywhere: the cycle phase's, not the zone's (zone stance kept for reference).
        so = segs_out[seg]
        so["zone_bias"] = so["bias"]
        if so["phase"]:
            so["bias"] = so["phase"]["stance"]
        so["momentum"] = PH.momentum(seg, rates, frames, so["phase"])
    return {
        "method": {
            "hard_weights": {PILLAR_LABEL[k]: v for k, v in HARD_WEIGHTS.items()},
            "qual_weight": QUAL_WEIGHT,
            "zones": [{"from": lo, "name": n, "bias": b} for lo, n, b, _ in ZONES],
            "note": "Each pillar is a percentile vs its own history. Missing pillars are dropped and the remaining weights rescaled.",
        },
        "segments": segs_out,
        "_scored": scored,  # popped by build.py (rulebook backtests); never written
    }


def regimes(seg: str, df: pd.DataFrame, rate: pd.Series | None, units: pd.DataFrame, hold: int = 3) -> list:
    """Zone regimes over the full history with hysteresis: a new zone counts
    only after it has held for `hold` consecutive weeks."""
    s = df["score"].dropna()
    if len(s) < 10:
        return []
    zones = [zone_of(v)["name"] for v in s.values]
    out, cur, start = [], zones[0], 0
    run_zone, run_len = None, 0
    for i, z in enumerate(zones):
        if z == cur:
            run_zone, run_len = None, 0
            continue
        if z == run_zone:
            run_len += 1
        else:
            run_zone, run_len = z, 1
        if run_len >= hold:
            j = i - hold + 1
            out.append((cur, start, j - 1))
            cur, start = z, j
            run_zone, run_len = None, 0
    out.append((cur, start, len(zones) - 1))
    rs = rate.dropna() if rate is not None else None
    res = []
    for z, a, b in out:
        t0, t1 = s.index[a], s.index[b]
        seg_sc = s.iloc[a:b + 1]
        mv = None
        if rs is not None and len(rs):
            i0, i1 = rs.index.searchsorted(t0), rs.index.searchsorted(t1)
            if i0 < len(rs) and i1 < len(rs) and rs.iloc[i0] > 0:
                mv = r((rs.iloc[i1] / rs.iloc[i0] - 1) * 100, 1)
        q = units[(units.seg == seg) & units.quote.notna() &
                  units.week.between(t0 - pd.Timedelta(weeks=2), t0 + pd.Timedelta(weeks=3))]
        quote = None
        if len(q):
            q = _good_quotes(q)
            target = 1 if z in ("Firm", "Overheated") else (-1 if z in ("Soft", "Distress") else 0)
            qq = q.loc[(q.spot - target * 3).abs().sort_values().index[0]] if target else q.iloc[0]
            quote = {"desk": qq.desk, "date": qq.published.strftime("%Y-%m-%d"), "text": _cap(qq.quote)}
        weeks = b - a + 1
        imp = weeks * (abs(float(seg_sc.mean()) - 50) / 50 + 0.2)
        res.append({"zone": z, "start": t0.strftime("%Y-%m-%d"), "end": t1.strftime("%Y-%m-%d"),
                    "weeks": int(weeks), "peak": r(seg_sc.max(), 1), "low": r(seg_sc.min(), 1),
                    "avg": r(seg_sc.mean(), 1), "rate_move_pct": mv, "quote": quote,
                    "importance": r(imp, 2)})
    return res
