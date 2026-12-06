"""Broker Pulse: weekly -5..+5 sentiment waves per segment (spec sections 5, 6, 10).

Input : data/sentiment/scores_v2.parquet.gz (scripts/sentiment/score_v2.py)
Output: dict for data/kb_site/broker_pulse.json (+ frames reused by other builders)

Method (also shown in the methodology drawer):
  * desk reading  = mean of a desk's statements on a segment for the trading
    week the report covers (Mon/Tue reports -> previous week).
  * consensus     = mean over the segment's core desk basket (tier-4
    aggregators never included) of each desk's reading minus its own house
    bias. House bias is the desk's average gap to the basket, estimated only
    from earlier weeks (expanding, shrunk toward 0 with k=26 weeks), so a
    persistently optimistic desk joining or leaving the panel does not move
    the line, and no future data is used.
  * moving averages 4/8/12 weeks over the weekly grid (missing weeks skipped,
    at least half the window present).
  * bands         = expanding 10th/90th percentile of the 8W average, using
    only weeks before t, after a 104-week burn-in.
  * seasonal ref. = expanding median of the same ISO week (+-1) in earlier years.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

from scripts.intel.common import (
    ALL_SEGS, ANCHOR, BASKET, CANON, FREIGHT_SEGS, SECTORS, SEG_LABEL, SENT,
    TIER, TIER_LABEL, UNIT_SEG, period_end, r, series_list, signed, plural,
)

HOUSE_K = 26
BURN_IN = 104


def load_units() -> pd.DataFrame:
    p = SENT / "scores_v2.parquet.gz"
    df = pd.read_parquet(p)
    df["seg"] = df["segment"].map(UNIT_SEG)
    df = df[df.seg.notna()].copy()
    df["desk"] = df["source"].map(lambda s: CANON.get(s, s))
    df["tier"] = df["desk"].map(lambda s: TIER.get(s, 4))
    df["published"] = pd.to_datetime(df["issue_date"], errors="coerce")
    df = df[df.published.notna()]
    df["week"] = df["published"].map(period_end)
    df["drivers"] = df["drivers"].map(lambda x: json.loads(x) if isinstance(x, str) else (x or []))
    # same text republished by two channels of one desk counts once
    df = df.sort_values("published").drop_duplicates(["desk", "seg", "week", "text_hash"])
    return df


def _grid(idx_min, idx_max):
    return pd.date_range(idx_min, idx_max, freq="W-FRI")


def _ma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=max(1, n // 2)).mean()


def _expanding_q(s: pd.Series, q: float, burn: int = BURN_IN) -> pd.Series:
    out = pd.Series(np.nan, index=s.index)
    vals = s.values
    hist = []
    for i, v in enumerate(vals):
        if len(hist) >= burn:
            out.iloc[i] = float(np.quantile(hist, q))
        if not math.isnan(v):
            hist.append(v)
    return out


def _seasonal(s: pd.Series) -> pd.Series:
    out = pd.Series(np.nan, index=s.index)
    wk = s.index.isocalendar().week.values
    yr = s.index.isocalendar().year.values
    df = pd.DataFrame({"v": s.values, "w": wk, "y": yr}, index=s.index)
    for i in range(len(df)):
        w, y = df.w.iloc[i], df.y.iloc[i]
        prev = df[(df.y < y) & ((df.w - w).abs() <= 1)].v.dropna()
        if len(prev) >= 3:
            out.iloc[i] = float(prev.median())
    return out


def consensus(df_seg: pd.DataFrame, metric: str, basket: list[str]):
    """Desk-adjusted consensus for one segment/metric. Returns frame on weekly grid."""
    d = df_seg[df_seg.desk.isin(basket) & df_seg[metric].notna()]
    if d.empty:
        return None, None
    desk_wk = d.groupby(["week", "desk"])[metric].agg(["mean", "count"]).reset_index()
    piv = desk_wk.pivot(index="week", columns="desk", values="mean").sort_index()
    cnt = desk_wk.pivot(index="week", columns="desk", values="count").sort_index()
    grid = _grid(piv.index.min(), piv.index.max())
    piv = piv.reindex(grid)
    cnt = cnt.reindex(grid)
    raw = piv.mean(axis=1)
    # house bias, expanding, shrunk
    gap_sum = pd.Series(0.0, index=piv.columns)
    gap_n = pd.Series(0.0, index=piv.columns)
    adj_vals = []
    for t in piv.index:
        row = piv.loc[t]
        act = row.dropna()
        if act.empty:
            adj_vals.append(np.nan)
            continue
        bias = (gap_sum / (gap_n + HOUSE_K)).reindex(act.index).fillna(0.0)
        adj_vals.append(float((act - bias).mean()))
        # update with this week's gaps (used from next week on)
        if len(act) >= 2:
            g = act - act.mean()
            gap_sum[g.index] += g
            gap_n[g.index] += 1
    adj = pd.Series(adj_vals, index=piv.index).clip(-5, 5)
    out = pd.DataFrame({
        "raw": raw, "adj": adj,
        "min": piv.min(axis=1), "max": piv.max(axis=1),
        "sigma": piv.std(axis=1, ddof=0).where(piv.notna().sum(axis=1) >= 2),
        "n_desks": piv.notna().sum(axis=1), "n_stmts": cnt.sum(axis=1, min_count=1),
    })
    return out, piv


def inflection(ma8: pd.Series, lo: pd.Series, hi: pd.Series) -> dict:
    s = ma8.dropna()
    if len(s) < 6:
        return {"state": "Insufficient history", "code": "na"}
    last = s.iloc[-1]
    slope = last - s.iloc[-5] if len(s) >= 5 else 0.0
    l, h = lo.reindex(s.index).iloc[-1], hi.reindex(s.index).iloc[-1]
    if not math.isnan(l) and last <= l and slope > 0.15:
        return {"state": "Turning up from trough", "code": "turn_up", "slope_4w": r(slope)}
    if not math.isnan(h) and last >= h and slope < -0.15:
        return {"state": "Rolling over from peak", "code": "roll_over", "slope_4w": r(slope)}
    if slope > 0.15:
        return {"state": "Rising", "code": "rising", "slope_4w": r(slope)}
    if slope < -0.15:
        return {"state": "Declining", "code": "declining", "slope_4w": r(slope)}
    return {"state": "Flat", "code": "flat", "slope_4w": r(slope)}


def _shrunk(mean, n, prior, k=3.0):
    if n == 0 or mean is None:
        return None
    return (mean * n + prior * k) / (n + k)


# --------------------------------------------------------------------------
# themes (TF-IDF style 4w vs 52w) and wording diff
# --------------------------------------------------------------------------
_STOP = set("""a an the and or of to in on at for from by with as is are was were be been being this that these those it its
there their they them we our you your he she his her which who whom what when where while than then so such but if into over
under about after before during week weeks market markets rates rate levels level owners charterers vessels vessel ships ship
tonnes mt dwt ws usd day per k m mill last next this also still more less some any all most much many few very further
around about remain remained remains has have had will would could should may might can across basis trip trips done fixed
fixture fixtures reported seen saw sentiment activity cargo cargoes route routes
report reports chartering source daily round tce translates toward towards end early late mid start beginning region
january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept
oct nov dec monday tuesday wednesday thursday friday weekend year years month months today yesterday previous compared
average index indices baltic exchange fearnleys gibson affinity intermodal xclusiv signal breakwave banchero costa
advanced star asia giving gave give saw see seeing going went come came like just well good""".split())
_WORD = re.compile(r"[a-z][a-z\-]{2,}")


def _terms(text: str) -> list[str]:
    w = [x for x in _WORD.findall(text.lower()) if x not in _STOP]
    return w + [f"{a} {b}" for a, b in zip(w, w[1:])]


def themes(df: pd.DataFrame, asof: pd.Timestamp) -> dict:
    recent = df[df.week > asof - pd.Timedelta(weeks=4)]
    base = df[(df.week <= asof - pd.Timedelta(weeks=4)) & (df.week > asof - pd.Timedelta(weeks=56))]
    if recent.empty or base.empty:
        return {"emerging": [], "receding": []}

    def freq(frame):
        c, desks = Counter(), {}
        for t, d in zip(frame.text, frame.desk):
            ts = set(_terms(t))
            c.update(ts)
            for x in ts:
                desks.setdefault(x, set()).add(d)
        return c, max(1, len(frame)), desks
    cr, nr, dr = freq(recent)
    cb, nb, _ = freq(base)
    rows = []
    for term in set(cr) | set(cb):
        a, b = cr.get(term, 0), cb.get(term, 0)
        if a + b < 6:
            continue
        pr, pb = (a + 0.5) / (nr + 1), (b + 0.5) / (nb + 1)
        rows.append((term, a, b, math.log(pr / pb), pr, pb))
    rows.sort(key=lambda x: x[3], reverse=True)
    em = [{"term": t, "recent_share": r(pr * 100, 1), "base_share": r(pb * 100, 1), "lift": r(math.exp(l), 1)}
          for t, a, b, l, pr, pb in rows if a >= 4 and " " in t and len(dr.get(t, ())) >= 2][:12]
    rc = [{"term": t, "recent_share": r(pr * 100, 1), "base_share": r(pb * 100, 1), "lift": r(math.exp(l), 2)}
          for t, a, b, l, pr, pb in sorted(rows, key=lambda x: x[3]) if b >= 12 and " " in t][:12]
    return {"emerging": em, "receding": rc, "recent_statements": nr, "base_statements": nb}


_TONE_WORDS = ["firm", "firmer", "firming", "tight", "tighter", "strong", "stronger", "bullish", "rising", "improving",
               "positive", "busy", "active", "soft", "softer", "softening", "weak", "weaker", "bearish", "falling",
               "declining", "quiet", "slow", "long list", "lengthening", "pressure", "steady", "stable", "balanced",
               "sideways", "flat", "mixed", "uncertain", "volatile", "fragile", "recovering", "rebound", "surge",
               "plunge", "collapse", "record", "peak", "bottom", "floor", "ceiling", "oversupply", "ballast"]


def wording_diff(prev_text: str, cur_text: str) -> dict:
    a, b = prev_text.lower(), cur_text.lower()
    pa = [w for w in _TONE_WORDS if re.search(r"\b" + re.escape(w) + r"\b", a)]
    pb = [w for w in _TONE_WORDS if re.search(r"\b" + re.escape(w) + r"\b", b)]
    return {"added": [w for w in pb if w not in pa][:6], "dropped": [w for w in pa if w not in pb][:6]}


# --------------------------------------------------------------------------
# main builder
# --------------------------------------------------------------------------
def build(df: pd.DataFrame | None = None) -> tuple[dict, dict]:
    df = load_units() if df is None else df
    asof = df.week.max()
    frames: dict[str, pd.DataFrame] = {}
    waves = {}
    for seg in ALL_SEGS:
        dseg = df[df.seg == seg]
        if dseg.empty:
            continue
        basket = BASKET.get(seg, [])
        out = {}
        for metric in ("spot", "outlook"):
            c, piv = consensus(dseg, metric, basket)
            if c is None:
                continue
            out[metric] = (c, piv)
        if "spot" not in out:
            continue
        c, piv = out["spot"]
        g = c.index
        spot = c["adj"]
        fr = pd.DataFrame({"spot": spot}, index=g)
        if "outlook" in out:
            fr["outlook"] = out["outlook"][0]["adj"].reindex(g)
        else:
            fr["outlook"] = np.nan
        # spread from statements that carry both scores
        both = dseg[dseg.desk.isin(basket) & dseg.spot.notna() & dseg.outlook.notna()]
        spr = (both.assign(sp=both.outlook - both.spot).groupby("week").sp.mean()).reindex(g)
        fr["spread"] = spr
        hedge = dseg[dseg.desk.isin(basket)].groupby("week").hedge.mean().reindex(g)
        fr["hedge"] = hedge
        for m in ("spot", "outlook", "spread"):
            for n in (4, 8, 12):
                fr[f"{m}_ma{n}"] = _ma(fr[m], n)
        fr["p10"] = _expanding_q(fr["spot_ma8"], 0.10)
        fr["p90"] = _expanding_q(fr["spot_ma8"], 0.90)
        fr["p15"] = _expanding_q(fr["spot_ma8"], 0.15)
        fr["p85"] = _expanding_q(fr["spot_ma8"], 0.85)
        fr["seasonal"] = _seasonal(fr["spot"])
        fr["min"], fr["max"], fr["sigma"] = c["min"], c["max"], c["sigma"]
        fr["n_desks"], fr["n_stmts"] = c["n_desks"], c["n_stmts"]
        fr["hedge_ma8"] = _ma(fr["hedge"], 8)
        frames[seg] = fr

        # anchor desk series (single-broker mode)
        anc = ANCHOR.get(seg)
        anc_s = dseg[dseg.desk == anc].groupby("week").spot.mean().reindex(g)
        # per-desk series for compare mode (desks with >= 26 weeks)
        per = {}
        for desk in piv.columns:
            s = piv[desk]
            if s.notna().sum() >= 26:
                per[desk] = series_list(s, 2)
        yrs = fr.groupby(fr.index.year)["spot"].mean()
        inf = inflection(fr["spot_ma8"], fr["p15"], fr["p85"])
        last = fr.iloc[-1]
        last_obs = fr["spot"].last_valid_index()
        # OOS extreme backtest of the rate is attached later (track builder)
        waves[seg] = {
            "label": SEG_LABEL[seg],
            "basket": basket, "anchor": anc,
            "weeks": [d.strftime("%Y-%m-%d") for d in g],
            "spot": series_list(fr["spot"]), "outlook": series_list(fr["outlook"]),
            "spread": series_list(fr["spread"]),
            **{f"{m}_ma{n}": series_list(fr[f"{m}_ma{n}"]) for m in ("spot", "outlook", "spread") for n in (4, 8, 12)},
            "min": series_list(fr["min"]), "max": series_list(fr["max"]),
            "sigma": series_list(fr["sigma"]), "p10": series_list(fr["p10"]), "p90": series_list(fr["p90"]),
            "seasonal": series_list(fr["seasonal"]),
            "n_desks": [int(x) if not math.isnan(x) else 0 for x in fr["n_desks"].fillna(0)],
            "n_stmts": [int(x) if not math.isnan(x) else 0 for x in fr["n_stmts"].fillna(0)],
            "anchor_spot": series_list(anc_s), "per_desk": per,
            "annual_means": {str(int(y)): r(v) for y, v in yrs.items() if not math.isnan(v)},
            "unique_weeks": int(fr["spot"].notna().sum()),
            "first_week": g[0].strftime("%Y-%m-%d"),
            "latest": {
                "week": last_obs.strftime("%Y-%m-%d") if last_obs is not None else None,
                "spot": r(fr["spot"].loc[last_obs]) if last_obs is not None else None,
                "spot_ma8": r(last["spot_ma8"]), "outlook_ma8": r(last["outlook_ma8"]),
                "spread_ma8": r(last["spread_ma8"]), "sigma": r(last["sigma"]),
                "n_desks": int(last["n_desks"]) if not math.isnan(last["n_desks"]) else 0,
                "n_stmts": int(last["n_stmts"]) if not math.isnan(last["n_stmts"]) else 0,
                "p10": r(last["p10"]), "p90": r(last["p90"]), "seasonal": r(last["seasonal"]),
                "hedge_ma8": r(last["hedge_ma8"]),
                "inflection": inf,
            },
        }

    # ---- sector summary bars (statement-weighted, shrunk k=3) -------------
    sectors = {}
    recent = df[(df.week > asof - pd.Timedelta(weeks=1)) & (df.tier <= 3) & df.spot.notna()]
    prior4 = df[(df.week <= asof - pd.Timedelta(weeks=4)) & (df.week > asof - pd.Timedelta(weeks=5)) & (df.tier <= 3) & df.spot.notna()]
    for sec, segs in {**SECTORS, "all_shipping": FREIGHT_SEGS}.items():
        rr = recent[recent.seg.isin(segs)]
        hist = df[df.seg.isin(segs) & (df.tier <= 3) & df.spot.notna() & (df.week > asof - pd.Timedelta(weeks=156))]
        prior = float(hist.spot.mean()) if len(hist) else 0.0
        n = len(rr)
        m = float(rr.spot.mean()) if n else None
        p4 = prior4[prior4.seg.isin(segs)]
        sectors[sec] = {
            "label": SEG_LABEL[sec], "week": asof.strftime("%Y-%m-%d"),
            "n_stmts": n, "mean_raw": r(m), "shrunk": r(_shrunk(m, n, prior)),
            "prior_3y": r(prior), "four_weeks_ago": r(p4.spot.mean()) if len(p4) else None,
            "sample": "thin" if n < 5 else ("limited" if n < 10 else "ok"),
            "by_segment": {s: int((rr.seg == s).sum()) for s in segs},
        }

    # ---- heatmap: desk x segment, last 4 weeks mean spot ---------------------
    win = df[(df.week > asof - pd.Timedelta(weeks=4)) & df.spot.notna() & (df.tier <= 3)]
    hm = win.groupby(["desk", "seg"]).spot.agg(["mean", "count"]).reset_index()
    heat = defaultdict(dict)
    for x in hm.itertuples():
        heat[x.desk][x.seg] = {"v": r(x.mean), "n": int(x.count)}

    # ---- leaderboard -------------------------------------------------------
    lead = []
    for desk, g in win.groupby("desk"):
        hist = df[(df.desk == desk) & df.spot.notna()]
        house = float(hist.spot.mean()) if len(hist) else 0.0
        sd = float(hist.spot.std()) if len(hist) > 10 else None
        m = float(g.spot.mean())
        lead.append({"desk": desk, "tier": TIER.get(desk, 4), "tier_label": TIER_LABEL[TIER.get(desk, 4)],
                     "mean_4w": r(m), "n": int(len(g)), "house_mean": r(house),
                     "z": r((m - house) / sd) if sd else None,
                     "segments": sorted(g.seg.map(SEG_LABEL).unique().tolist())})
    lead.sort(key=lambda x: x["mean_4w"])

    # ---- driver sentiment ----------------------------------------------------
    def drv_table(frame):
        rows = defaultdict(list)
        for x in frame.itertuples():
            for d in (x.drivers or [])[:4]:
                k = re.sub(r"\s+", " ", str(d).strip().lower())
                if 2 < len(k) < 32:
                    rows[k].append(x.spot)
        return rows
    cur = drv_table(win)
    prev = drv_table(df[(df.week <= asof - pd.Timedelta(weeks=4)) & (df.week > asof - pd.Timedelta(weeks=8)) & df.spot.notna()])
    drivers = []
    for k, v in cur.items():
        if len(v) < 3:
            continue
        pv = prev.get(k, [])
        drivers.append({"driver": k[:1].upper() + k[1:], "n": len(v), "mean": r(np.mean(v)),
                        "pos": sum(1 for x in v if x > 0), "neg": sum(1 for x in v if x < 0),
                        "delta_4w": r(np.mean(v) - np.mean(pv)) if len(pv) >= 3 else None})
    drivers.sort(key=lambda x: -x["n"])
    drivers = drivers[:16]

    # ---- voice cards: latest statement per desk x segment + previous --------
    cards = []
    for (desk, seg), g in df[df.tier <= 3].groupby(["desk", "seg"]):
        g = g.sort_values("published")
        cur_u = g.iloc[-1]
        if cur_u.week < asof - pd.Timedelta(weeks=3):
            continue
        prev_u = g.iloc[-2] if len(g) > 1 else None
        cards.append({
            "desk": desk, "segment": seg, "segment_label": SEG_LABEL[seg],
            "tier": TIER.get(desk, 4),
            "published": cur_u.published.strftime("%Y-%m-%d"), "week": cur_u.week.strftime("%Y-%m-%d"),
            "spot": r(cur_u.spot, 0), "outlook": r(cur_u.outlook, 0),
            "quote": cur_u.quote if isinstance(cur_u.quote, str) and cur_u.quote else None,
            "text": _clean_text(cur_u.text)[:900],
            "prev": None if prev_u is None else {
                "published": prev_u.published.strftime("%Y-%m-%d"), "spot": r(prev_u.spot, 0),
                "outlook": r(prev_u.outlook, 0)},
            "diff": wording_diff(prev_u.text, cur_u.text) if prev_u is not None else None,
        })
    cards.sort(key=lambda c: (c["segment"], c["desk"]))

    # ---- lexicon / uncertainty ------------------------------------------------
    uncertainty = {s: {"hedge_ma8": waves[s]["latest"]["hedge_ma8"],
                       "series": series_list(frames[s]["hedge_ma8"].iloc[-156:], 3),
                       "weeks": [d.strftime("%Y-%m-%d") for d in frames[s].index[-156:]]}
                   for s in waves}

    # ---- tiers / baskets -------------------------------------------------------
    pubs = df.groupby("desk").agg(n=("text_hash", "size"), first=("published", "min"), last=("published", "max"))
    tiers = {d: {"tier": TIER.get(d, 4), "tier_label": TIER_LABEL[TIER.get(d, 4)], "statements": int(x["n"]),
                 "first": x["first"].strftime("%Y-%m-%d"), "last": x["last"].strftime("%Y-%m-%d"),
                 "in_consensus": TIER.get(d, 4) <= 3}
             for d, x in pubs.iterrows()}

    payload = {
        "as_of_week": asof.strftime("%Y-%m-%d"),
        "scale": {"min": -5, "max": 5, "view": "owner",
                  "note": "+5 = extreme tightness, owners set terms; −5 = distress, earnings at or below operating cost."},
        "publisher_tiers": tiers,
        "segment_baskets": {s: BASKET[s] for s in waves},
        "waves": waves, "sectors": sectors, "heatmap": heat, "leaderboard": lead,
        "drivers": drivers, "themes": themes(df[df.tier <= 3], asof), "voice_cards": cards,
        "uncertainty": uncertainty,
        "totals": {"statements": int(len(df)), "desks": int(df.desk.nunique()),
                   "first": df.published.min().strftime("%Y-%m-%d"),
                   "last": df.published.max().strftime("%Y-%m-%d"),
                   "tier4_excluded": int((df.tier == 4).sum()),
                   "local_model": int(df.pv.astype(str).str.startswith("local").sum()) if "pv" in df else 0},
    }
    return payload, frames


_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def _clean_text(t: str) -> str:
    t = _MD_LINK.sub(r"\1", t or "")
    t = re.sub(r"\*\*Tags:\*\*.*$", "", t, flags=re.S)
    t = re.sub(r"For daily [^.]*Baltic Exchange please visit[^.]*\.?", "", t)
    t = re.sub(r"\*Chart:[^*]*\*", "", t)
    t = re.sub(r">\s*\*\*(Interactive Data|Figure)[^\n]*", "", t)
    t = t.replace("**", "").replace("\x1f", " ")
    t = re.sub(r"[\x00-\x08\x0b-\x1f]", " ", t)
    return re.sub(r"\s+", " ", t).strip()
