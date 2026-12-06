"""Point-in-time replay of the buy/sell call: what would the decision card have said,
week by week, using only what was known that week? And did it catch the big turns?

The call follows the cycle phase (phase.py): buy near the lows, sell near the highs,
hold in between. The weekly evidence below only sets how hard to lean (BUY vs LEAN BUY,
SELL vs LEAN AVOID); it can no longer flip the direction. Calls are judged on the next
12 months. The evidence-only call is kept as "timing" and scored alongside for comparison.

For every segment and every week t the card's evidence is rebuilt from data dated
before t, with outcomes that were already known at t:

* neighbours   - the 60 past weeks whose pillar mix was closest to week t, drawn only
                 from weeks at least 26 weeks before t (their 6-month outcome was known);
* zone x momentum, zone - past weeks in the same Cycle Score zone (and momentum side);
* desk rules   - each rule switched on at t, scored by its own record up to t;
* broker extremes - consensus 8-week tone beyond its trailing 10th/90th percentile.

Cycle percentiles are trailing, so the state at t never uses later prices. Each line's
edge is its median 26-week forward move minus the median of all known past weeks, capped
at +/-30 points, then blended with the same weights and call ladder as ask.decision_card.
Differences from the live card: no peak-risk downgrade (needs alert history we do not
keep) and the book rules are left out (their wording was read in 2026). The desk-rule
thresholds were also chosen in 2026 with the owner's buying dates in mind, so treat that
line as partly in-sample; every other line is out of sample.

Turning points are pivots of the benchmark itself (4-week average), alternating peaks
and troughs where the move to the next pivot is at least +60% (rally) or -40% (slump).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from scripts.intel import phase as PH
from scripts.intel import rulebook
from scripts.intel.common import HARD_WEIGHTS, zone_of
from scripts.intel.cycle import _episodes, _fwd_members

H = 26
WEIGHTS = {"neighbours": 0.40, "zone_momentum": 0.25, "zone": 0.10, "rules": 0.15, "brokers": 0.10}
CALLS = ["SELL / AVOID", "LEAN AVOID", "HOLD", "LEAN BUY", "BUY"]
SEGS = ["capesize", "panamax", "supramax", "handysize", "vlcc", "suezmax", "aframax", "mr_clean", "lng", "vlgc",
        "dry_bulk", "tanker", "gas"]
START_HIST = 156  # weeks of state history before the first replayed week
RALLY, SLUMP = 0.60, -0.40


def _r(x, n=1):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), n)


def _line(fw: pd.Series, mask: pd.Series, known: pd.Series, base: float, min_n=20, min_ep=3):
    sel = mask & known & fw.notna()
    v = fw[sel]
    if len(v) < min_n or _episodes(v.index) < min_ep:
        return None
    return {"excess": float(v.median() - base), "up": float((v > 0).mean() * 100), "n": int(len(v)),
            "ep": _episodes(v.index)}


def _call(ev: dict) -> tuple[float | None, float | None, str | None, str]:
    num = den = 0.0
    ups = []
    for k, s in ev.items():
        if not s:
            continue
        w = WEIGHTS[k] * min(1.0, s["n"] / 40)
        num += w * max(-30.0, min(30.0, s["excess"]))
        den += w
        ups.append(s["up"])
    if not den:
        return None, None, None, "Low"
    edge = num / den
    p_up = sum(ups) / len(ups)
    if edge >= 10 and p_up >= 60:
        i = 4
    elif edge >= 4:
        i = 3
    elif edge <= -10 and p_up <= 45:
        i = 0
    elif edge <= -4:
        i = 1
    else:
        i = 2
    xs = [s["excess"] for s in ev.values() if s]
    agree = sum(1 for x in xs if (x > 0) == (edge > 0) and abs(x) >= 2)
    conf = "High" if agree == len(xs) and len(xs) >= 3 else "Medium" if agree >= max(2, len(xs) - 1) else "Low"
    # Overlapping weeks are not independent: confidence also needs separate market
    # episodes behind every line of evidence (8+ for High, 4+ for Medium).
    ep = min((s.get("ep", 99) for s in ev.values() if s), default=0)
    if ep < 4:
        conf = "Low"
    elif ep < 8 and conf == "High":
        conf = "Medium"
    if conf == "Low" and i in (0, 4):
        i = 1 if i == 0 else 3
    return edge, p_up, CALLS[i], conf


def replay_segment(seg: str, scored: dict, rates: dict, frames: dict) -> pd.DataFrame | None:
    df = scored.get(seg)
    if df is None or "score" not in df:
        return None
    s = df["score"].dropna()
    if len(s) < START_HIST + 52:
        return None
    idx = s.index
    fw = _fwd_members(seg, idx, rates, H)
    if fw.notna().sum() < 104:
        return None
    fw52 = _fwd_members(seg, idx, rates, 52)
    ht = PH.heat(seg, scored, rates)
    pt = PH.track(ht, PH.peak_trigger(seg, scored, rates, ht)).reindex(idx, method="ffill") if ht is not None and len(ht) else pd.Series(0, index=idx)
    cols = [c for c in HARD_WEIGHTS if c in df and df[c].notna().sum() >= 156]
    X = df.loc[idx, cols]
    zone = s.map(lambda v: zone_of(v)["name"])
    mom = df.loc[idx, "spot_momentum"] if "spot_momentum" in df else pd.Series(np.nan, index=idx)
    masks = {}
    for rule in rulebook.DESK_RULES:
        if rule["segments"] and seg not in rule["segments"]:
            continue
        m = rulebook._desk_mask(rule["id"], seg, df, scored, rates)
        if m is not None:
            masks[rule["id"]] = m.reindex(idx).fillna(False).astype(bool)
    tone = frames.get(seg)
    if tone is not None and not tone.empty and {"spot_ma8", "p10", "p90"} <= set(tone.columns):
        t = tone.reindex(idx, method="ffill", limit=1)
        hi, lo = (t["spot_ma8"] >= t["p90"]).fillna(False), (t["spot_ma8"] <= t["p10"]).fillna(False)
    else:
        hi = lo = None
    rows = []
    for i in range(START_HIST, len(idx)):
        t0 = idx[i]
        known = pd.Series(idx <= t0 - pd.Timedelta(weeks=H), index=idx)
        kf = fw[known & fw.notna()]
        if len(kf) < 104:
            continue
        base = float(kf.median())
        ev = {}
        now = X.loc[t0]
        use = [c for c in cols if not pd.isna(now[c])]
        if len(use) >= 2:
            hist = X.loc[known.values, use].dropna()
            hist = hist[hist.index.isin(kf.index)]
            if len(hist) >= 120:
                d = np.sqrt(((hist - now[use].astype(float)) ** 2).sum(axis=1) / len(use))
                nn = d.nsmallest(60).index
                v = fw[nn]
                if _episodes(nn) >= 3:
                    ev["neighbours"] = {"excess": float(v.median() - base), "up": float((v > 0).mean() * 100), "n": int(len(v)),
                                        "ep": _episodes(nn)}
        z = zone.iloc[i]
        if not pd.isna(mom.iloc[i]):
            side = (mom >= 50) if mom.iloc[i] >= 50 else (mom < 50)
            ev["zone_momentum"] = _line(fw, (zone == z) & side, known, base)
        ev["zone"] = _line(fw, zone == z, known, base)
        on = []
        for rid, m in masks.items():
            if m.iloc[i]:
                x = _line(fw, m, known, base)
                if x:
                    on.append((rid, x))
        if on:
            ev["rules"] = {"excess": float(np.mean([x["excess"] for _, x in on])),
                           "up": float(np.mean([x["up"] for _, x in on])), "n": int(min(x["n"] for _, x in on))}
        if hi is not None and (hi.iloc[i] or lo.iloc[i]):
            ev["brokers"] = _line(fw, hi if hi.iloc[i] else lo, known, base, min_n=10, min_ep=2)
        edge, p_up, _timing, conf = _call(ev)
        ph = int(pt.iloc[i]) if pt.iloc[i] == pt.iloc[i] else 0
        call = PH.call_for(ph, edge)
        rows.append({"week": t0, "score": float(s.iloc[i]), "zone": z, "edge": edge, "p_up": p_up, "call": call,
                     "phase": ph, "timing": _timing, "fwd52": fw52.iloc[i],
                     "confidence": conf, "rules_on": [rid for rid, _ in on], "fwd26": fw.iloc[i], "base": base,
                     "lines": {k: _r(v["excess"]) for k, v in ev.items() if v}})
    return pd.DataFrame(rows).set_index("week") if rows else None


def _bench(seg: str, idx: pd.DatetimeIndex, rates: dict) -> pd.Series | None:
    members = rulebook.SECTOR_MEMBERS.get(seg) or {"gas": ["lng", "vlgc"]}.get(seg) or [seg]
    cols = []
    for m in members:
        w = rulebook._weekly_rate(m, idx, rates)
        if w is not None and w.notna().sum() > 52:
            cols.append(w / w.rolling(260, min_periods=52).median())  # scale-free so members can be averaged
    if not cols:
        return None
    return pd.concat(cols, axis=1).mean(axis=1).rolling(4, min_periods=2).mean()


def pivots(b: pd.Series) -> list[dict]:
    """Alternating peaks/troughs where the move to the next pivot is >= RALLY or <= SLUMP."""
    b = b.dropna()
    if len(b) < 52:
        return []
    out, mode = [], None
    hi_t = lo_t = b.index[0]
    for t, v in b.items():
        if v > b[hi_t]:
            hi_t = t
        if v < b[lo_t]:
            lo_t = t
        if mode != "up" and v >= b[lo_t] * (1 + RALLY):
            out.append(("trough", lo_t))
            mode, hi_t = "up", t
        elif mode != "down" and v <= b[hi_t] * (1 + SLUMP):
            out.append(("peak", hi_t))
            mode, lo_t = "down", t
    res = []
    for k, (kind, t) in enumerate(out):
        nxt = out[k + 1][1] if k + 1 < len(out) else b.index[-1]
        seg_b = b[t:nxt]
        ext = seg_b.max() if kind == "trough" else seg_b.min()
        res.append({"kind": kind, "week": t, "move": float(ext / b[t] - 1), "to": seg_b.idxmax() if kind == "trough" else seg_b.idxmin()})
    return res


def turn_audit(seg: str, rp: pd.DataFrame, b: pd.Series, frames: dict) -> list[dict]:
    tone = frames.get(seg)
    out = []
    for p in pivots(b):
        t = p["week"]
        win = rp[(rp.index > t - pd.Timedelta(weeks=12)) & (rp.index <= t)]
        if win.empty:
            continue
        want = ("BUY", "LEAN BUY") if p["kind"] == "trough" else ("SELL / AVOID", "LEAN AVOID")
        wrong_set = ("SELL / AVOID", "LEAN AVOID") if p["kind"] == "trough" else ("BUY", "LEAN BUY")
        last8 = win[win.index > t - pd.Timedelta(weeks=8)]
        right_share = float(last8.call.isin(want).mean()) if len(last8) else 0.0
        wrong_share = float(last8.call.isin(wrong_set).mean()) if len(last8) else 0.0
        hit = win[win.call.isin(want)]
        after = rp[(rp.index > t) & (rp.index <= t + pd.Timedelta(weeks=13))]
        a8 = after[after.index <= t + pd.Timedelta(weeks=8)]
        # caught: most of the 8 weeks before the turn already pointed the right way;
        # wrong way: most of them pointed the other way; late: the right call came within
        # 8 weeks after the turn and held for most of them; missed: anything else.
        if right_share >= 0.5:
            verdict, first = "caught", hit.index[0]
        elif wrong_share >= 0.5:
            verdict, first = "wrong way", None
        elif len(a8) and a8.call.isin(want).mean() >= 0.5:
            verdict, first = "late", a8[a8.call.isin(want)].index[0]
        else:
            verdict, first = "missed", None
        wrong = win[win.call.isin(wrong_set)]
        br = None
        if tone is not None and not tone.empty:
            tt = tone[(tone.index > t - pd.Timedelta(weeks=12)) & (tone.index <= t)]
            if tt["spot_ma8"].notna().any():
                br = {"spot_ma8": _r(tt["spot_ma8"].dropna().iloc[-1]),
                      "outlook_ma8": _r(tt["outlook_ma8"].dropna().iloc[-1]) if "outlook_ma8" in tt and tt["outlook_ma8"].notna().any() else None,
                      "p10": _r(tt["p10"].dropna().iloc[-1]) if tt["p10"].notna().any() else None,
                      "p90": _r(tt["p90"].dropna().iloc[-1]) if tt["p90"].notna().any() else None}
        out.append({"kind": p["kind"], "week": t.strftime("%Y-%m-%d"), "extreme": p["to"].strftime("%Y-%m-%d"),
                    "move_pct": _r(p["move"] * 100, 0), "verdict": verdict,
                    "first_signal": first.strftime("%Y-%m-%d") if first is not None else None,
                    "lead_weeks": int((t - first).days // 7) if first is not None else None,
                    "calls_before": win.call.value_counts().to_dict(), "wrong_way_weeks": int(len(wrong)),
                    "right_share_8w": _r(right_share * 100, 0),
                    "edge_at_turn": _r(win.edge.iloc[-1]), "rules_on": sorted({r for rr in win.rules_on for r in rr}),
                    "brokers": br})
    return out


def scorecard(rp: pd.DataFrame) -> dict:
    """Each call judged on what the benchmark did over the next 12 months (cycle calls)."""
    done = rp[rp.fwd52.notna()]
    out = {}
    for c in CALLS:
        x = done[done.call == c]
        if len(x) < 5:
            continue
        good = (x.fwd52 > 0) if c in ("BUY", "LEAN BUY") else (x.fwd52 < 0) if c in ("SELL / AVOID", "LEAN AVOID") else None
        out[c] = {"weeks": int(len(x)), "episodes": _episodes(x.index), "median_fwd52": _r(x.fwd52.median()),
                  "excess_vs_all": _r(x.fwd52.median() - done.fwd52.median()),
                  "right_pct": _r(good.mean() * 100, 0) if good is not None else None}
    if len(done) > 20:
        out["_corr"] = _r(done[["phase", "fwd52"]].corr(method="spearman").iloc[0, 1], 2)
        out["_weeks"] = int(len(done))
        b, sl = done[done.phase == 1].fwd52, done[done.phase == -1].fwd52
        out["_phase"] = {"buy_weeks": int(len(b)), "sell_weeks": int(len(sl)),
                         "buy_median_fwd52": _r(b.median()) if len(b) else None,
                         "sell_median_fwd52": _r(sl.median()) if len(sl) else None,
                         "all_median_fwd52": _r(done.fwd52.median()),
                         "changes_per_year": _r((rp.phase != rp.phase.shift()).sum() / max(1, len(rp) / 52), 1)}
        # the old weekly card (evidence only, no cycle phase) for comparison
        tb = done[done.timing.isin(["BUY", "LEAN BUY"])].fwd52
        ts = done[done.timing.isin(["SELL / AVOID", "LEAN AVOID"])].fwd52
        tdir = rp.timing.map({"BUY": 1, "LEAN BUY": 1, "SELL / AVOID": -1, "LEAN AVOID": -1}).fillna(0)
        out["_weekly"] = {"buy_weeks": int(len(tb)), "sell_weeks": int(len(ts)),
                          "buy_median_fwd52": _r(tb.median()) if len(tb) else None,
                          "sell_median_fwd52": _r(ts.median()) if len(ts) else None,
                          "changes_per_year": _r((tdir != tdir.shift()).sum() / max(1, len(rp) / 52), 1)}
    return out


def _sector_frames(frames: dict) -> dict:
    """Broker tone for the sectors: the average of their member segments."""
    out = dict(frames)
    for sec in ("dry_bulk", "tanker", "gas"):
        mem = rulebook.SECTOR_MEMBERS.get(sec) or {"gas": ["lng", "vlgc"]}.get(sec) or []
        parts = [frames[m][[c for c in ("spot_ma8", "outlook_ma8", "p10", "p90") if c in frames[m]]]
                 for m in mem if m in frames and frames[m] is not None and "spot_ma8" in frames[m]]
        if parts:
            out[sec] = pd.concat(parts).groupby(level=0).mean().sort_index()
    return out


def broker_read(turns: list[dict]) -> dict | None:
    """What brokers' 8-week outlook said at the bottoms vs at the tops."""
    res = {}
    for kind in ("trough", "peak"):
        ol = [t["brokers"]["outlook_ma8"] for t in turns
              if t["kind"] == kind and t.get("brokers") and t["brokers"].get("outlook_ma8") is not None]
        if ol:
            right = sum(1 for v in ol if (v >= 0.5 if kind == "trough" else v <= -0.5))
            wrong = sum(1 for v in ol if (v <= -0.5 if kind == "trough" else v >= 0.5))
            res[kind] = {"n": len(ol), "outlook_avg": _r(sum(ol) / len(ol)), "right_way": right, "wrong_way": wrong}
    return res or None


def build(scored: dict, rates: dict, frames: dict) -> tuple[dict, dict]:
    segs, lazy = {}, {}
    tone_frames = _sector_frames(frames)  # broker context at turns only; the call uses the live inputs
    for seg in SEGS:
        rp = replay_segment(seg, scored, rates, frames)
        if rp is None or rp.empty:
            continue
        b = _bench(seg, rp.index.union(scored[seg].index), rates)
        turns = turn_audit(seg, rp, b, tone_frames) if b is not None else []
        tw = turn_audit(seg, rp.assign(call=rp.timing), b, {}) if b is not None else []
        last = rp.iloc[-1]
        segs[seg] = {"first": rp.index[0].strftime("%Y-%m-%d"), "last": rp.index[-1].strftime("%Y-%m-%d"),
                     "now": {"call": last.call, "edge": _r(last.edge), "confidence": last.confidence, "phase": PH.NAMES[int(last.phase)]},
                     "scorecard": scorecard(rp), "turns": turns,
                     "turns_summary": {k: sum(1 for t in turns if t["verdict"] == k) for k in ("caught", "late", "missed", "wrong way")},
                     "broker_read": broker_read(turns),
                     "turns_weekly": {k: sum(1 for t in tw if t["verdict"] == k) for k in ("caught", "late", "missed", "wrong way")}}
        bw = b.reindex(rp.index) if b is not None else None
        lazy[seg] = {"weeks": [d.strftime("%Y-%m-%d") for d in rp.index], "edge": [_r(v) for v in rp.edge],
                     "call": list(rp.call), "fwd26": [_r(v) for v in rp.fwd26], "fwd52": [_r(v) for v in rp.fwd52],
                     "phase": [int(v) for v in rp.phase],
                     "bench": [_r(v, 3) for v in bw] if bw is not None else None,
                     "lines": list(rp.lines)}
    pooled = {}
    for c in CALLS:
        rows = [v["scorecard"][c] for k, v in segs.items() if c in v["scorecard"] and k not in ("dry_bulk", "tanker", "gas")]
        if rows:
            w = sum(r["weeks"] for r in rows)
            pooled[c] = {"weeks": w, "segments": len(rows),
                         "right_pct": _r(sum((r["right_pct"] or 0) * r["weeks"] for r in rows) / w, 0) if rows[0]["right_pct"] is not None else None,
                         "excess_vs_all": _r(sum(r["excess_vs_all"] * r["weeks"] for r in rows) / w)}
    allt = [t for k, s in segs.items() if k not in ("dry_bulk", "tanker", "gas") for t in s["turns"]]
    br = {}
    for k, v in segs.items():
        if k in ("dry_bulk", "tanker", "gas") or not v.get("broker_read"):
            continue
        for kind, x in v["broker_read"].items():
            a = br.setdefault(kind, {"n": 0, "sum": 0.0, "right_way": 0, "wrong_way": 0})
            a["n"] += x["n"]; a["sum"] += x["outlook_avg"] * x["n"]; a["right_way"] += x["right_way"]; a["wrong_way"] += x["wrong_way"]
    broker_pooled = {kind: {"n": a["n"], "outlook_avg": _r(a["sum"] / a["n"]), "right_way": a["right_way"], "wrong_way": a["wrong_way"]}
                     for kind, a in br.items() if a["n"]}
    def _pool(key):
        rows = [v["scorecard"].get(key) for k, v in segs.items() if k not in ("dry_bulk", "tanker", "gas") and v["scorecard"].get(key)]
        res = {}
        for side in ("buy", "sell"):
            xs = [(x[side + "_median_fwd52"], x[side + "_weeks"]) for x in rows if x.get(side + "_median_fwd52") is not None and x[side + "_weeks"]]
            w = sum(n for _, n in xs)
            res[side + "_median_fwd52"] = _r(sum(m * n for m, n in xs) / w) if w else None
            res[side + "_weeks"] = w
        cp = [x["changes_per_year"] for x in rows if x.get("changes_per_year") is not None]
        res["changes_per_year"] = _r(sum(cp) / len(cp), 1) if cp else None
        return res
    tws = {k: sum(v["turns_weekly"][k] for kk, v in segs.items() if kk not in ("dry_bulk", "tanker", "gas")) for k in ("caught", "late", "missed", "wrong way")}
    summary = {"pooled": pooled, "phase": _pool("_phase"), "weekly": {**_pool("_weekly"), "turns": tws}, "broker_read": broker_pooled, "turns": {k: sum(1 for t in allt if t["verdict"] == k) for k in ("caught", "late", "missed", "wrong way")},
               "method": __doc__.split("\n\n", 1)[1].strip()}
    return {"segments": segs, "summary": summary}, lazy
