"""Track Record: which desks' tone carried information about the next moves.

For every directional statement (|score| >= 1) the "call" is the desk's
outlook score when it states one, otherwise its spot score. The call is
evaluated against the segment's benchmark rate from the first weekly print
AFTER the publication date (published + 1 day), so nothing a desk could not
have known is used.

Per desk (and desk x segment):
  hit rate at +1w/+4w/+8w (sign of call == sign of the rate change, flat
  moves skipped, random baseline 50%), Wilson 95% interval, average move
  after bullish and after bearish calls, Bull-Bear spread, profit factor
  (gains / losses of a unit position taken in the call's direction for 4w),
  optimism bias (share of bullish calls minus share of rising 4w windows),
  house mean, classification Follow / Neutral / Contrarian / Low sample.
Extreme readings: statements with |call| >= 4 and consensus 8W >= +2.5 / <= -2.5.
Explicit forecasts: the forecast ledger (data/kb_site/scorecard.json), cleaned.
"""
from __future__ import annotations

import json
import math
import re

import numpy as np
import pandas as pd

from scripts.intel.common import (
    CANON, SEG_LABEL, SITE, TIER, TIER_LABEL, r, wilson,
)

HORIZONS = {"1w": 1, "4w": 4, "8w": 8}
MIN_N = 30

PUB_CANON = {
    "Breakwave Advisors": "Breakwave", "Gibson Shipbrokers": "Gibson",
    "Affinity Shipbrokers": "Affinity", "Intermodal Shipbrokers": "Intermodal",
    "Xclusiv Shipbrokers Inc.": "Xclusiv", "Poten & Partners": "Poten",
    "Drewry Maritime Research": "Drewry", "The Signal Group": "Signal",
    "GMS Inc.": "GMS", "Star Asia Shipbroking": "Star Asia", "Best Oasis Limited": "Best Oasis",
    "Clarksons Hellas": "Clarksons", "Fearnleys PDF": "Fearnleys",
    "VesselsValue (via Hellenic Shipping News)": "VesselsValue",
}
SCORE_SEG = {"mr_lr": "mr_clean", "coal": "coal", "brent": "brent"}
SEG_EXTRA_LABEL = {"coal": "Coal", "brent": "Brent crude"}


def _fwd_table(rates: dict[str, pd.Series]) -> dict[str, pd.DataFrame]:
    out = {}
    for seg, s in rates.items():
        s = s.dropna()
        s = s[s > 0]
        f = pd.DataFrame({"px": s})
        for k, h in HORIZONS.items():
            f[k] = s.shift(-h) / s - 1
        f["12w"] = s.shift(-12) / s - 1
        out[seg] = f
    return out


def _entry(f: pd.DataFrame, published: pd.Series) -> pd.DataFrame:
    idx = f.index.searchsorted(published + pd.Timedelta(days=1), side="left")
    ok = idx < len(f)
    res = pd.DataFrame(index=published.index, columns=f.columns, dtype=float)
    res.loc[ok] = f.iloc[idx[ok]].values
    return res


def _stats(calls: pd.DataFrame) -> dict:
    out = {"n": int(len(calls))}
    for k in HORIZONS:
        d = calls[calls[k].notna() & (calls[k] != 0)]
        hits = int((np.sign(d.call) == np.sign(d[k])).sum())
        n = int(len(d))
        lo, hi = wilson(hits, n)
        out[k] = {"n": n, "hits": hits, "hit_rate": r(hits / n, 4) if n else None,
                  "ci_low": r(lo, 4), "ci_high": r(hi, 4)}
    d4 = calls[calls["4w"].notna()]
    bull, bear = d4[d4.call > 0]["4w"], d4[d4.call < 0]["4w"]
    out["avg_fwd_4w_bull"] = r(bull.mean() * 100, 2) if len(bull) else None
    out["avg_fwd_4w_bear"] = r(bear.mean() * 100, 2) if len(bear) else None
    out["bull_bear_spread"] = (r((bull.mean() - bear.mean()) * 100, 2)
                               if len(bull) >= 5 and len(bear) >= 5 else None)
    pnl = np.sign(d4.call) * d4["4w"]
    gains, losses = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum()
    out["profit_factor"] = r(gains / losses, 2) if losses > 0 and len(pnl) >= 10 else None
    if len(d4):
        out["optimism_bias_pct"] = r(((d4.call > 0).mean() - (d4["4w"] > 0).mean()) * 100, 1)
    out["house_mean"] = r(calls.score.mean(), 2)
    h = out["4w"]
    if h["n"] < MIN_N:
        cls = "Low sample"
    elif h["ci_low"] is not None and h["ci_low"] > 0.5:
        cls = "Follow"
    elif h["ci_high"] is not None and h["ci_high"] < 0.5:
        cls = "Contrarian"
    else:
        cls = "Neutral"
    out["classification"] = cls
    return out


def tone_record(units: pd.DataFrame, rates: dict[str, pd.Series]) -> dict:
    fwd = _fwd_table(rates)
    rows = []
    for seg, f in fwd.items():
        u = units[(units.seg == seg) & (units.tier <= 3)].copy()
        u["call"] = u.outlook.where(u.outlook.notna(), u.spot)
        u["score"] = u.spot
        u = u[u.call.notna() & (u.call.abs() >= 1)]
        if u.empty:
            continue
        e = _entry(f, u.published)
        rows.append(pd.concat([u[["desk", "seg", "published", "call", "score", "spot", "outlook"]], e], axis=1))
    if not rows:
        return {}
    allc = pd.concat(rows)
    allc = allc[allc.published >= pd.Timestamp("2004-01-01")]
    by_desk, by_desk_seg = [], []
    for desk, g in allc.groupby("desk"):
        st = _stats(g)
        st.update({"desk": desk, "tier": TIER.get(desk, 4), "tier_label": TIER_LABEL[TIER.get(desk, 4)],
                   "segments": sorted(g.seg.map(SEG_LABEL).unique().tolist()),
                   "first": g.published.min().strftime("%Y-%m-%d"), "last": g.published.max().strftime("%Y-%m-%d")})
        by_desk.append(st)
        for seg, gs in g.groupby("seg"):
            if len(gs) < 10:
                continue
            s2 = _stats(gs)
            s2.update({"desk": desk, "segment": seg, "segment_label": SEG_LABEL[seg]})
            by_desk_seg.append(s2)
    by_desk.sort(key=lambda x: (x["4w"]["hit_rate"] or 0), reverse=True)
    by_desk_seg.sort(key=lambda x: (x["4w"]["hit_rate"] or 0), reverse=True)
    ext = allc[allc.call.abs() >= 4]
    ext_rows = []
    for desk, g in ext.groupby("desk"):
        if len(g) < 8:
            continue
        st = _stats(g)
        st.update({"desk": desk})
        ext_rows.append(st)
    ext_rows.sort(key=lambda x: (x["4w"]["hit_rate"] or 0), reverse=True)
    return {"by_desk": by_desk, "by_desk_segment": by_desk_seg, "extreme_statements": ext_rows,
            "n_calls": int(len(allc)), "baseline": 0.5,
            "first": allc.published.min().strftime("%Y-%m-%d")}


def consensus_extremes(frames: dict[str, pd.DataFrame], rates: dict[str, pd.Series]) -> dict:
    """Forward 12w benchmark move after the consensus 8W average left its
    out-of-sample p10/p90 band (or crossed +-2.5)."""
    out = {}
    fwd = _fwd_table(rates)
    for seg, fr in frames.items():
        if seg not in fwd:
            continue
        f = fwd[seg]
        ma = fr["spot_ma8"]
        px = f["12w"].reindex(ma.index, method="ffill", limit=1)
        base = px.dropna()
        res = {"base_avg_12w": r(base.mean() * 100, 1) if len(base) else None, "n_base": int(len(base))}
        for name, mask in (("above_p90", ma > fr["p90"]), ("below_p10", ma < fr["p10"]),
                           ("above_2_5", ma >= 2.5), ("below_2_5", ma <= -2.5)):
            v = px[mask.fillna(False)].dropna()
            res[name] = {"weeks": int(len(v)), "avg_12w": r(v.mean() * 100, 1) if len(v) else None,
                         "share_up": r((v > 0).mean() * 100, 0) if len(v) else None}
        out[seg] = res
    return out


def lead_lag(units: pd.DataFrame, frames: dict[str, pd.DataFrame]) -> dict:
    out = {}
    for seg, fr in frames.items():
        cons = fr["spot"]
        u = units[(units.seg == seg) & (units.tier <= 3) & units.spot.notna()]
        rows = []
        for desk, g in u.groupby("desk"):
            s = g.groupby("week").spot.mean().reindex(cons.index)
            if s.notna().sum() < 52:
                continue
            cors = {}
            for k in range(-4, 5):
                a, b = s, cons.shift(-k)
                m = a.notna() & b.notna()
                if m.sum() >= 40:
                    cors[k] = float(np.corrcoef(a[m], b[m])[0, 1])
            if not cors:
                continue
            best = max(cors, key=lambda k: cors[k])
            rows.append({"desk": desk, "corr": {str(k): r(v, 2) for k, v in cors.items()},
                         "best_lag": best, "best_corr": r(cors[best], 2),
                         "read": ("leads consensus by %d week%s" % (best, "" if best == 1 else "s")) if best > 0
                         else ("lags consensus by %d week%s" % (-best, "" if best == -1 else "s")) if best < 0
                         else "moves with consensus"})
        if rows:
            out[seg] = sorted(rows, key=lambda x: -x["best_lag"])
    return out


_MDLINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def clean_quote(q: str) -> str:
    q = _MDLINK.sub(r"\1", q or "")
    q = re.sub(r"\[([^\]]+)\]\([^)\s]*\)?", r"\1", q)  # links, including ones cut off mid-URL
    q = re.sub(r"https?://\S+", "", q)  # bare URLs
    q = re.sub(r"(^|\s)>\s*", " ", q)  # blockquote markers
    q = re.sub(r"Figure\s+\d+\s*:[^.]*\.?", "", q, flags=re.I)  # figure captions
    q = re.sub(r"\*\*?|__", "", q)
    q = re.sub(r"[\x00-\x08\x0b-\x1f]", " ", q)
    return re.sub(r"\s+", " ", q).strip()


def clean_benchmark(b: str) -> str:
    parts = []
    for p in (b or "").split(" + "):
        p = p.split("|", 1)[-1] if "::" in p else p
        p = p.replace("\x1f", " · ").strip()
        p = re.sub(r"\s*·\s*usd/day$", " ($/day)", p, flags=re.I)
        parts.append(p)
    seen, codes = [], set()
    for p in parts:
        code = p.split()[0] if p.split() else p
        if p not in seen and code not in codes:  # TD3C-TCE MEG-China + TD3C-TCE AG-China -> one route
            seen.append(p)
            codes.add(code)
    return " + ".join(seen)


def forecasts() -> dict:
    p = SITE / "scorecard.json"
    if not p.exists():
        return {}
    d = json.load(open(p, encoding="utf-8"))

    def pub(x):
        return PUB_CANON.get(x, x)

    def seg(x):
        s = SCORE_SEG.get(x, x)
        return SEG_LABEL.get(s) or SEG_EXTRA_LABEL.get(s) or s

    agg = {}
    for row in d.get("by_publisher_segment", []):
        k = (pub(row["publisher"]), seg(row["segment"]))
        a = agg.setdefault(k, {"n": 0, "hits": 0})
        a["n"] += row["n"]
        a["hits"] += row["hits"]
    table = []
    for (p_, s_), a in agg.items():
        lo, hi = wilson(a["hits"], a["n"])
        table.append({"desk": p_, "segment_label": s_, "n": a["n"], "hits": a["hits"],
                      "hit_rate": r(a["hits"] / a["n"], 4) if a["n"] else None,
                      "ci_low": r(lo, 4), "ci_high": r(hi, 4)})
    table.sort(key=lambda x: (-(x["n"] >= 10), -(x["hit_rate"] or 0)))
    recent = [{"desk": pub(x["publisher"]), "segment_label": seg(x["segment"]),
               "direction": x["direction"], "actual": x.get("actual"), "hit": x.get("hit"),
               "published": x["published"], "horizon_days": x.get("horizon_days"),
               "benchmark": clean_benchmark(x.get("benchmark")), "quote": clean_quote(x.get("quote"))[:400]}
              for x in d.get("recent_resolved", [])]
    open_calls = [{"desk": pub(x["publisher"]), "segment_label": seg(x["segment"]),
                   "direction": x["direction"], "published": x["published"],
                   "status": x.get("status"), "reason": (x.get("reason") or "").capitalize(),
                   "quote": clean_quote(x.get("quote"))[:400]}
                  for x in d.get("open_calls", [])]
    m = d.get("meta", {}).get("source_counts", {})
    bench = {seg(k): sorted(set(clean_benchmark(v) for v in vals[1:] or vals[:1]))
             for k, vals in d.get("benchmarks", {}).items()}
    return {"table": table, "recent_resolved": recent, "open_calls": open_calls,
            "counts": {"claims": m.get("forecast_claims"), "scored": m.get("matched"),
                       "open": m.get("open"), "unresolved": m.get("unresolved")},
            "unresolved_breakdown": d.get("meta", {}).get("unresolved_breakdown"),
            "benchmarks": bench, "kb_through": d.get("meta", {}).get("kb_through")}


def build(units: pd.DataFrame, frames: dict, rates: dict) -> dict:
    return {
        "method": {"baseline": "50% (direction of the next benchmark move, flat moves excluded)",
                   "entry": "first weekly benchmark print after the publication date"},
        "tone": tone_record(units, rates),
        "consensus_extremes": consensus_extremes(frames, rates),
        "lead_lag": lead_lag(units, frames),
        "forecasts": forecasts(),
    }
