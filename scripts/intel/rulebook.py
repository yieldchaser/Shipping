"""The rulebook: cycle-timing rules from the reference books, tested on data.

Input: data/sentiment/rulebook_raw.jsonl.gz (paraphrased rules mapped to a
fixed indicator vocabulary, from scripts/intel/rulebook_extract.py) and the
weekly pillar frames behind the Cycle Score (trailing percentiles, so every
test is out-of-sample).

For each cluster of rules that say the same thing (indicator + condition +
direction) and each segment with a benchmark rate:
  * signal weeks = weeks where the condition held (excluding the last 52 so
    outcomes are known);
  * outcome = benchmark move over the next 26 and 52 weeks;
  * excess = median outcome on signal weeks minus the median of all weeks;
  * hit = share of signal weeks where the benchmark moved the way the rule says;
  * verdict: Supported / Contradicted / Not proven, needing at least 3
    separate episodes and 20 weeks.
Rules about things the site has no history for (orderbook, demolition,
investor flows) are listed as not testable rather than dropped.
"""
from __future__ import annotations

import gzip
import json
from collections import defaultdict

import numpy as np
import pandas as pd

from scripts.intel.common import REPO, SEG_LABEL, r
from scripts.intel.cycle import _episodes, _fwd_members

RAW = REPO / "data" / "sentiment" / "rulebook_raw.jsonl.gz"

COND_NORM = {"very_low": "low", "low": "low", "below": "low", "extreme_pessimism": "low",
             "very_high": "high", "high": "high", "above": "high", "extreme_optimism": "high",
             "rising": "rising", "falling": "falling"}
DIRECTION = {"buy_ships": 1, "order_newbuilding": 1, "charter_in_long": 1, "expect_rates_up": 1, "stay_spot": 1,
             "sell_ships": -1, "avoid_ordering": -1, "charter_out_long": -1, "scrap_old_ships": -1,
             "expect_rates_down": -1}
ACTION_WORD = {1: "buy / expect rates to rise", -1: "sell / expect rates to fall"}
IND_LABEL = {
    "freight_rate_level": "Freight earnings", "rate_momentum": "Rate momentum",
    "secondhand_price_level": "Second-hand ship prices", "asset_price_vs_earnings": "Ship prices vs earnings",
    "time_charter_vs_spot": "Period rates vs spot", "ffa_curve": "Forward curve vs spot",
    "market_sentiment": "Market sentiment (broker tone)", "demand_growth": "Cargo demand",
    "orderbook": "Orderbook / ordering", "demolition": "Scrapping", "newbuild_vs_secondhand": "Second-hand vs newbuild prices",
    "investor_flows": "Investor money flows",
}
COND_LABEL = {"low": "low", "high": "high", "rising": "rising", "falling": "falling"}
TESTED_SEGS = ["dry_bulk", "tanker", "capesize", "panamax", "supramax", "handysize", "vlcc", "suezmax", "aframax",
               "mr_clean", "lng", "vlgc", "container"]
# the owner's own buying windows (dry bulk lows), checked explicitly
CASES = [("2019-02-08", "Feb 2019 low"), ("2020-04-24", "Apr 2020 COVID low"), ("2023-02-17", "Feb 2023 low"),
         ("2023-06-30", "Jun 2023 low"), ("2025-02-14", "Feb 2025 low"), ("2025-06-13", "Jun 2025 low")]


def _mask(ind: str, cond: str, df: pd.DataFrame, tone: pd.DataFrame | None) -> pd.Series | None:
    lv = lambda c: df[c] if c in df else None  # noqa: E731
    if ind == "freight_rate_level":
        s = lv("rate_level")
    elif ind == "secondhand_price_level":
        s = lv("asset_values")
    elif ind == "demand_growth":
        s = lv("demand_flow")
    elif ind in ("time_charter_vs_spot", "ffa_curve"):
        s = lv("term_structure")
    elif ind == "rate_momentum":
        s = lv("spot_momentum")
        if s is None:
            return None
        return {"rising": s >= 65, "high": s >= 65, "falling": s <= 35, "low": s <= 35}.get(cond)
    elif ind == "asset_price_vs_earnings":
        if "asset_values" not in df or "rate_level" not in df:
            return None
        g = df["asset_values"] - df["rate_level"]
        return {"high": g >= 25, "low": g <= -25}.get(cond)
    elif ind == "market_sentiment":
        if tone is None or tone.empty:
            return None
        t = tone.reindex(df.index, method="ffill", limit=1)
        return {"high": t["spot_ma8"] >= t["p90"], "low": t["spot_ma8"] <= t["p10"],
                "rising": t["spot_ma8"].diff(4) >= 1, "falling": t["spot_ma8"].diff(4) <= -1}.get(cond)
    else:
        return None
    if s is None:
        return None
    return {"low": s <= 20, "high": s >= 80, "rising": s.diff(8) >= 15, "falling": s.diff(8) <= -15}.get(cond)


DRY = {"capesize", "panamax", "supramax", "handysize", "dry_bulk"}
SECTOR_MEMBERS = {"dry_bulk": ["capesize", "panamax", "supramax", "handysize"],
                  "tanker": ["vlcc", "suezmax", "aframax", "mr_clean"]}
# Rules distilled from the owner's own buying record (Jan 2019, Mar-Apr 2020, H1 2023, H1 2025) and the
# classic contrarian maxim. Thresholds are round numbers fixed before testing; the dip rule also reports a
# 3x3 robustness grid (drawdown 20/30/40% x level cap 50/60/70) so a lucky threshold cannot carry it.
DESK_RULES = [
    {"id": "desk.dip_buy", "direction": 1, "segments": None,
     "headline": "Buy the dip: rates down 30%+ from their 6-month high while the 5-year level is not stretched (percentile 60 or below)",
     "rationale": "Sharp pull-backs in a market that was never overheated are usually seasonal or sentiment-driven, and mean-revert. This is the owner's Jan 2019 / Mar 2020 / 2023 / 2025 pattern."},
    {"id": "desk.falling_knife", "direction": -1, "segments": None,
     "headline": "Do not catch a falling knife: rates down 30%+ from a high level (5-year percentile above 60)",
     "rationale": "A sharp fall from elevated levels is often the start of a cyclical downturn, not a dip."},
    {"id": "desk.q1_seasonal", "direction": 1, "segments": DRY,
     "headline": "Dry bulk Q1 weakness: January-March with rates below their 1-year median",
     "rationale": "Chinese New Year, South American grain timing and Australian weather depress Q1 dry bulk rates; they typically recover by mid-year."},
    {"id": "desk.deep_discount", "direction": 1, "segments": None,
     "headline": "Deep discount: rates more than 25% below their 1-year median",
     "rationale": "Earnings far below their recent norm tend to revert as idle capacity is absorbed."},
]


def _weekly_rate(seg: str, idx: pd.DatetimeIndex, rates: dict) -> pd.Series | None:
    if seg not in rates:
        return None
    rt = rates[seg].dropna()
    rt = rt[rt > 0]
    if rt.empty:
        return None
    return rt.reindex(rt.index.union(idx)).sort_index().ffill(limit=2).reindex(idx)


def _desk_mask_one(rid: str, seg: str, idx, rates, level: pd.Series | None, dd_th=0.30, lvl_cap=60):
    rt = _weekly_rate(seg, idx, rates)
    if rt is None:
        return None
    if rid in ("desk.dip_buy", "desk.falling_knife"):
        if level is None:
            return None
        dd = rt / rt.rolling(26, min_periods=20).max() - 1
        lv = level.reindex(idx)
        return (dd <= -dd_th) & ((lv <= lvl_cap) if rid == "desk.dip_buy" else (lv > lvl_cap))
    med = rt.rolling(52, min_periods=40).median()
    if rid == "desk.q1_seasonal":
        return pd.Series(idx.month.isin([1, 2, 3]), index=idx) & (rt < med)
    if rid == "desk.deep_discount":
        return rt < med * 0.75
    return None


def _desk_mask(rid, seg, df, scored, rates, **kw):
    """Segment mask; a sector counts as 'on' when at least half its members are."""
    members = SECTOR_MEMBERS.get(seg)
    if not members:
        lvl = df["rate_level"] if "rate_level" in df else None
        return _desk_mask_one(rid, seg, df.index, rates, lvl, **kw)
    ms = []
    for m in members:
        if m in scored and "rate_level" in scored[m]:
            mm = _desk_mask_one(rid, m, df.index, rates, scored[m]["rate_level"], **kw)
            if mm is not None:
                ms.append(mm.astype(float).where(mm.notna()))
    if not ms:
        return None
    share = pd.concat(ms, axis=1).mean(axis=1, skipna=True)
    return (share >= 0.5).where(share.notna())


def _records():
    """Yield extracted passages; tolerate a truncated last gzip member (run in progress)."""
    if not RAW.exists():
        return
    try:
        with gzip.open(RAW, "rt", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        return
    except EOFError:
        return


def clusters() -> list[dict]:
    cl = defaultdict(lambda: {"rules": [], "sources": defaultdict(int)})
    for rec in _records():
        for ru in rec.get("rules", []):
            cond = COND_NORM.get(ru["condition"])
            d = DIRECTION.get(ru["action"])
            if not cond or d is None or ru["indicator"] == "other":
                continue
            kind = ru.get("kind") or "pattern"
            if kind == "pattern" and ru["action"] not in ("expect_rates_up", "expect_rates_down"):
                # "high rates trigger an ordering wave" describes what owners do, not where rates go next
                kind = "herd"
            if kind == "herd":
                d = -d  # the crowd does this at the wrong time; the implied call is the opposite
            k = (ru["indicator"], cond, d)
            cl[k]["rules"].append({**ru, "kind": kind, "book": rec["title"]})
            cl[k]["sources"][rec["title"]] += 1
    out = []
    for (ind, cond, d), v in cl.items():
        rs = sorted(v["rules"], key=lambda x: (x["kind"] == "herd", -(x.get("strength") or 1), len(x["rule"])))
        verb = "are" if ind in ("secondhand_price_level", "freight_rate_level") else "is"
        subj = IND_LABEL.get(ind, ind)
        out.append({"id": f"{ind}.{cond}.{'up' if d > 0 else 'down'}", "kind": "book",
                    "herd_statements": sum(1 for x in rs if x["kind"] == "herd"),
                    "indicator": ind, "indicator_label": subj, "condition": cond, "direction": d,
                    "headline": f"When {subj.lower()} {verb} {COND_LABEL[cond]}: {ACTION_WORD[d]}",
                    "statements": len(rs), "books": len(v["sources"]),
                    "sources": sorted(v["sources"], key=lambda t: -v["sources"][t]),
                    "examples": [{"rule": x["rule"], "book": x["book"], "why": x.get("why"), "herd": x["kind"] == "herd"}
                                 for x in rs[:5]]})
    out.sort(key=lambda c: (-c["books"], -c["statements"]))
    return out


def _test(mask: pd.Series, fw: dict, d: int, cutoff) -> dict:
    m = mask.fillna(False) & (mask.index <= cutoff)
    res = {"weeks": int(m.sum()), "episodes": _episodes(mask.index[m])}
    for h in (26, 52):
        all_v = fw[h][fw[h].index <= cutoff].dropna()
        v = fw[h][m].dropna()
        if len(v) < 20 or all_v.empty:
            res[f"{h}w"] = {"n": int(len(v))}
            continue
        res[f"{h}w"] = {"n": int(len(v)), "median": r(float(v.median()), 1), "base": r(float(all_v.median()), 1),
                        "excess": r(float(v.median() - all_v.median()), 1),
                        "hit": r(float(((v > 0) if d > 0 else (v < 0)).mean() * 100), 0)}
    t = res.get("26w", {})
    if t.get("excess") is None or res["episodes"] < 3:
        res["verdict"] = "Not proven"
    elif d * t["excess"] >= 5 and t["hit"] >= 55:
        res["verdict"] = "Supported"
    elif d * t["excess"] <= -5 and t["hit"] <= 45:
        res["verdict"] = "Contradicted"
    else:
        res["verdict"] = "Not proven"
    return res


def _verdict_all(per: dict, testable: bool) -> tuple[dict, str]:
    vs = [t["verdict"] for t in per.values()]
    summ = {"supported": vs.count("Supported"), "contradicted": vs.count("Contradicted"),
            "not_proven": vs.count("Not proven"), "segments": len(vs)}
    v = ("Not testable with site data" if not testable else
         "Supported" if vs.count("Supported") >= max(2, vs.count("Contradicted") * 2) else
         "Contradicted" if vs.count("Contradicted") >= max(2, vs.count("Supported") * 2) else
         "Mixed" if vs.count("Supported") and vs.count("Contradicted") else "Not proven")
    return summ, v


def build(scored: dict, rates: dict, frames: dict) -> dict:
    cls = clusters()
    for d in DESK_RULES:
        cls.insert(0, {"id": d["id"], "kind": "desk", "indicator": "freight_rate_level", "indicator_label": "Freight earnings",
                       "condition": d["id"].split(".")[1], "direction": d["direction"], "headline": d["headline"],
                       "rationale": d["rationale"], "statements": 0, "books": 0,
                       "sources": ["Owner's buying record + contrarian maxim"], "examples": [],
                       "_segments": d["segments"]})
    fws, cut = {}, {}
    for seg in TESTED_SEGS:
        df = scored.get(seg)
        if df is None or df["score"].dropna().empty:
            continue
        idx = df["score"].dropna().index
        fws[seg] = {h: _fwd_members(seg, idx, rates, h) for h in (26, 52)}
        cut[seg] = idx[-1] - pd.Timedelta(weeks=52)
    masks = {}
    for c in cls:
        per, active = {}, []
        testable = False
        allowed = c.pop("_segments", None)
        for seg in fws:
            if allowed is not None and seg not in allowed:
                continue
            df = scored[seg].loc[fws[seg][26].index]
            if c["kind"] == "desk":
                m = _desk_mask(c["id"], seg, df, scored, rates)
            else:
                m = _mask(c["indicator"], c["condition"], df, frames.get(seg))
            if m is None:
                continue
            testable = True
            m = m.astype("boolean").fillna(False).astype(bool)
            masks[(c["id"], seg)] = m
            t = _test(m, fws[seg], c["direction"], cut[seg])
            t["active_now"] = bool(m.iloc[-1])
            if c["id"] == "desk.dip_buy":
                grid = []
                for dd_th in (0.20, 0.30, 0.40):
                    for cap in (50, 60, 70):
                        g = _desk_mask(c["id"], seg, df, scored, rates, dd_th=dd_th, lvl_cap=cap)
                        if g is None:
                            continue
                        gt = _test(g.astype("boolean").fillna(False).astype(bool), fws[seg], 1, cut[seg]).get("26w", {})
                        if gt.get("excess") is not None:
                            grid.append(gt["excess"])
                t["robust"] = {"variants": len(grid), "positive": sum(1 for x in grid if x > 0),
                               "min_excess": min(grid) if grid else None, "max_excess": max(grid) if grid else None}
            per[seg] = t
            if t["active_now"]:
                active.append(seg)
        c["testable"] = testable
        c["by_segment"] = per
        c["summary"], c["verdict"] = _verdict_all(per, testable)
        c["active_now"] = active
    # the owner's own buying dates: what the score said and which rules were switched on
    cases = []
    for seg in ("dry_bulk", "capesize", "panamax", "supramax", "handysize"):
        df = scored.get(seg)
        if df is None or seg not in fws:
            continue
        s = df["score"].dropna()
        for dt, label in CASES:
            i = s.index.searchsorted(pd.Timestamp(dt))
            if i >= len(s):
                continue
            w = s.index[i]
            val = lambda col: r(float(df.loc[w, col]), 0) if col in df and pd.notna(df.loc[w, col]) else None  # noqa: E731
            fv = lambda h: r(float(fws[seg][h].get(w)), 1) if pd.notna(fws[seg][h].get(w, np.nan)) else None  # noqa: E731
            on = [c["id"] for c in cls if (c["id"], seg) in masks and bool(masks[(c["id"], seg)].get(w, False))]
            cases.append({"segment": seg, "label": SEG_LABEL.get(seg, seg), "case": label, "week": w.strftime("%Y-%m-%d"),
                          "score": r(float(s.iloc[i]), 1), "rate_level": val("rate_level"), "asset_values": val("asset_values"),
                          "fwd_26w": fv(26), "fwd_52w": fv(52), "rules_on": on})
    books = sorted({s for c in cls if c["kind"] != "desk" for s in c["sources"]})
    book_cls = [c for c in cls if c["kind"] != "desk"]
    return {"method": __doc__.split("\n\n", 1)[1].strip(), "books": books, "rules": cls, "cases": cases,
            "totals": {"clusters": len(book_cls), "statements": sum(c["statements"] for c in book_cls),
                       "testable": sum(1 for c in book_cls if c.get("testable")),
                       "supported": sum(1 for c in book_cls if c.get("verdict") == "Supported"),
                       "contradicted": sum(1 for c in book_cls if c.get("verdict") == "Contradicted"),
                       "desk_rules": len(DESK_RULES)}}


def active_for(rb: dict, seg: str) -> list[dict]:
    """Rules that are switched on this week for a segment, with their track record there."""
    out = []
    for c in rb.get("rules", []):
        t = (c.get("by_segment") or {}).get(seg)
        if t and t.get("active_now"):
            out.append({"id": c["id"], "headline": c["headline"], "kind": c["kind"], "indicator": c["indicator"],
                        "condition": c["condition"], "direction": c["direction"], "books": c["books"],
                        "sources": c["sources"][:3], "verdict": t["verdict"], "test": t.get("26w", {}),
                        "test_52w": t.get("52w", {}), "episodes": t.get("episodes"), "weeks": t.get("weeks")})
    out.sort(key=lambda x: ({"Supported": 0, "Contradicted": 1}.get(x["verdict"], 2), -x["books"]))
    return out
