"""Today's Call: sector verdicts, segment matrix, weekly regime changes and
the executive brief (with a weekly archive for Prev / Next).

All prose is generated from the computed numbers by fixed templates: no
language model writes any sentence on this view, so nothing can be invented.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from scripts.intel.common import (
    FREIGHT_SEGS, SECTORS, SEG_LABEL, dmy, plural, r, signed, week_range, zone_of,
)

SECTOR_ORDER = ["dry_bulk", "tanker", "gas", "container"]


def _f(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else x


def tone_word(x):
    if x is None:
        return "no clear read"
    if x >= 2.5:
        return "strongly positive"
    if x >= 1.0:
        return "positive"
    if x > -1.0:
        return "balanced"
    if x > -2.5:
        return "negative"
    return "strongly negative"


def sector_verdict(sec: str, cyc: dict, pulse: dict) -> dict | None:
    c = cyc["segments"].get(sec)
    if not c:
        return None
    mem = [s for s in SECTORS[sec] if s in cyc["segments"]]
    mem_sorted = sorted(mem, key=lambda s: cyc["segments"][s]["score"], reverse=True)
    waves = pulse["waves"]
    ma = [waves[s]["latest"]["spot_ma8"] for s in mem if s in waves and waves[s]["latest"]["spot_ma8"] is not None]
    spr = [waves[s]["latest"]["spread_ma8"] for s in mem if s in waves and waves[s]["latest"]["spread_ma8"] is not None]
    tone = float(np.mean(ma)) if ma else None
    spread = float(np.mean(spr)) if spr else None
    desks = set()
    for s in mem:
        if s in waves:
            desks.update(waves[s]["basket"])
    sec_sum = pulse["sectors"].get(sec, {})
    n_now = sec_sum.get("n_stmts", 0)
    zone = c["zone"]
    flags = []
    if c["peak_risk"]:
        flags.append("Peak risk")
    if c["trough_watch"]:
        flags.append("Trough watch")
    badge = zone + (" · " + flags[0] if flags else "")
    # body text
    lead = {
        "Overheated": "Cycle is stretched.",
        "Firm": "Upswing is mature." if c["peak_risk"] else "Market is firm.",
        "Neutral": "No strong cycle signal.",
        "Soft": "Market is soft.",
        "Distress": "Market is at distress levels.",
    }[zone]
    parts = [lead]
    if len(mem_sorted) > 1:
        top, bot = mem_sorted[0], mem_sorted[-1]
        st, sb = cyc["segments"][top], cyc["segments"][bot]
        if st["score"] - sb["score"] >= 10:
            parts.append(f"{SEG_LABEL[top]} leads ({round(st['score'])}); {SEG_LABEL[bot]} lags ({round(sb['score'])}).")
        else:
            parts.append(f"Segments move together ({round(sb['score'])}–{round(st['score'])}).")
    if tone is not None:
        t = f"Broker tone {tone_word(tone)} ({signed(tone)} on the 8-week average)"
        if spread is not None and abs(spread) >= 0.5:
            t += ", outlook " + ("more cautious than the current week" if spread < 0 else "better than the current week")
        parts.append(t + ".")
    if c["divergence_weeks"] >= 3:
        parts.append(f"Tone and rates have disagreed for {c['divergence_weeks']} weeks.")
    chip = []
    if n_now:
        chip.append(plural(n_now, "statement") + " this week")
    if spread is not None:
        chip.append("brokers expect " + ("better" if spread >= 0.3 else "worse" if spread <= -0.3 else "little change")
                    + f" ({signed(spread)})")
    return {
        "sector": sec, "label": SEG_LABEL[sec], "score": round(c["score"]), "score_exact": c["score"],
        "zone": zone, "color": c["color"], "badge": badge, "bias": c["bias"], "chg_4w": c["chg_4w"],
        "text": " ".join(parts), "evidence": " · ".join(chip) if chip else None,
        "thin": n_now < 5, "tone_ma8": r(tone), "spread_ma8": r(spread),
        "phase": (c.get("phase") or {}).get("phase"), "momentum": c.get("momentum"),
        "members": [{"segment": s, "label": SEG_LABEL[s], "score": round(cyc["segments"][s]["score"]),
                     "zone": cyc["segments"][s]["zone"]} for s in mem_sorted],
    }


def segment_matrix(cyc: dict, pulse: dict) -> list:
    sp = pulse["waves"].get("sp", {}).get("latest", {}).get("spot_ma8")
    rows = []
    for s in FREIGHT_SEGS:
        c = cyc["segments"].get(s)
        if not c:
            continue
        w = pulse["waves"].get(s, {}).get("latest", {})
        status = []
        if c["peak_risk"]:
            status.append("Peak risk")
        if c["divergence_weeks"] >= 3:
            status.append(f"Brokers out of step with rates, {c['divergence_weeks']} wks")
        if c["zone"] == "Distress":
            status.append("Washed out: buy zone")
        if c["zone"] == "Overheated":
            status.append("Overheated: sell zone")
        rows.append({
            "segment": s, "label": SEG_LABEL[s], "sector": next(k for k, v in SECTORS.items() if s in v),
            "score": round(c["score"]), "score_exact": c["score"], "zone": c["zone"], "color": c["color"],
            "chg_4w": c["chg_4w"], "inflection": (w.get("inflection") or {}).get("state"),
            "tone_ma8": w.get("spot_ma8"), "outlook_spread": w.get("spread_ma8"),
            "asset_vs_spot": r(sp - w["spot_ma8"]) if sp is not None and w.get("spot_ma8") is not None else None,
            "n_desks": w.get("n_desks"), "status": " · ".join(status) if status else "Aligned",
            "phase": (c.get("phase") or {}).get("phase"), "momentum": c.get("momentum"),
        })
    rows.sort(key=lambda x: -x["score_exact"])
    return rows


def regime_changes(cyc: dict, pulse: dict, frames: dict) -> list:
    out = []
    for s, c in cyc["segments"].items():
        if s not in FREIGHT_SEGS:
            continue
        # Zone changes follow the regime rule (3 consecutive weeks) so that a
        # one-week dip across a boundary (e.g. 80 -> 79) is not reported as news.
        regs = c.get("regimes") or []
        sc = [x for x in c["history"]["score"] if x is not None]
        if regs and sc:
            last = regs[-1]
            prev = regs[-2]["zone"] if len(regs) >= 2 else None
            if last["weeks"] == 3 and last["end"] == c["week"] and prev and prev != last["zone"]:
                sev = "high" if last["zone"] in ("Overheated", "Distress") else "moderate"
                out.append({"severity": sev, "segment": SEG_LABEL[s],
                            "title": f"Confirmed move into {last['zone']} ({round(sc[-1])} / 100)",
                            "detail": f"Three weeks in {last['zone']} after {prev}. Stance (cycle phase): {c['bias'].lower()}."})
            else:
                z_now = zone_of(sc[-1])["name"]
                margin = min(abs(sc[-1] - e) for e in (20.5, 39.5, 60.5, 79.5))
                if z_now != last["zone"] and margin >= 1.5:
                    sev = "high" if z_now in ("Overheated", "Distress") else "low"
                    out.append({"severity": sev, "segment": SEG_LABEL[s],
                                "title": f"Reading {z_now} ({round(sc[-1])} / 100), not yet confirmed",
                                "detail": f"Still counted as {last['zone']}; the move is confirmed if it holds for 3 weeks."})
        if c["peak_risk"]:
            out.append({"severity": "high", "segment": SEG_LABEL[s], "title": "Peak risk",
                        "detail": c["attribution"]})
        if c["divergence_weeks"] >= 3 and not c["peak_risk"]:
            out.append({"severity": "moderate", "segment": SEG_LABEL[s],
                        "title": f"Tone and rates disagree for {c['divergence_weeks']} weeks",
                        "detail": "Broker tone and 13-week rate momentum point in opposite directions."})
        fr = frames.get(s)
        if fr is not None and len(fr) >= 2:
            ma, p10, p90 = fr["spot_ma8"], fr["p10"], fr["p90"]
            a, b = ma.iloc[-1], ma.iloc[-2]
            if not math.isnan(a) and not math.isnan(p90.iloc[-1]) and a > p90.iloc[-1] and not (b > p90.iloc[-2]):
                out.append({"severity": "moderate", "segment": SEG_LABEL[s], "title": "Broker tone above its 90th percentile band",
                            "detail": f"8-week average {signed(a)} vs band {signed(p90.iloc[-1])}. Historically a late-cycle reading."})
            if not math.isnan(a) and not math.isnan(p10.iloc[-1]) and a < p10.iloc[-1] and not (b < p10.iloc[-2]):
                out.append({"severity": "moderate", "segment": SEG_LABEL[s], "title": "Broker tone below its 10th percentile band",
                            "detail": f"8-week average {signed(a)} vs band {signed(p10.iloc[-1])}. Historically an early-recovery reading."})
        inf = pulse["waves"].get(s, {}).get("latest", {}).get("inflection", {})
        if inf.get("code") in ("turn_up", "roll_over"):
            out.append({"severity": "moderate", "segment": SEG_LABEL[s], "title": inf["state"],
                        "detail": f"8-week tone slope {signed(inf.get('slope_4w'))} over four weeks."})
    order = {"high": 0, "moderate": 1, "low": 2, "info": 3}
    out.sort(key=lambda x: order[x["severity"]])
    return out


def brief_for(week_idx: int, cyc: dict, pulse: dict, frames: dict) -> dict | None:
    """Brief for a past week (week_idx counts back from 0 = latest)."""
    secs = []
    for sec in SECTOR_ORDER:
        c = cyc["segments"].get(sec)
        if not c:
            continue
        h = c["history"]
        if len(h["score"]) <= week_idx:
            continue
        i = len(h["score"]) - 1 - week_idx
        sc = h["score"][i]
        if sc is None:
            continue
        wk = h["weeks"][i]
        z = zone_of(sc)
        prev = h["score"][i - 4] if i >= 4 else None
        mem_tone = []
        for s in SECTORS[sec]:
            fr = frames.get(s)
            if fr is not None:
                v = fr["spot_ma8"].asof(pd.Timestamp(wk)) if len(fr) else None
                if v is not None and not math.isnan(v):
                    mem_tone.append(v)
        secs.append((sec, sc, z, prev, float(np.mean(mem_tone)) if mem_tone else None, wk))
    if not secs:
        return None
    wk = max(s[5] for s in secs)
    lines = []
    for sec, sc, z, prev, tone, _ in secs:
        trend = ""
        if prev is not None:
            d = sc - prev
            trend = " and rising" if d >= 3 else (" and easing" if d <= -3 else "")
        t = f"{SEG_LABEL[sec]}: {z['name'].lower()} ({round(sc)} / 100){trend}"
        if tone is not None:
            t += f"; broker tone {tone_word(tone)}"
        lines.append(t + ".")
    ranked = sorted(secs, key=lambda s: -s[1])
    head = f"Hottest market (highest cycle score): {SEG_LABEL[ranked[0][0]]}"
    if ranked[-1][2]["name"] in ("Soft", "Distress"):
        head += f"; {SEG_LABEL[ranked[-1][0]]} is the weak spot"
    head += "."
    return {"week": wk, "label": f"Week ending {dmy(wk)}", "headline": head, "lines": lines}


def build(cyc: dict, pulse: dict, frames: dict, pipeline: dict | None, top_questions: list) -> dict:
    verdicts = [v for v in (sector_verdict(s, cyc, pulse) for s in SECTOR_ORDER) if v]
    matrix = segment_matrix(cyc, pulse)
    changes = regime_changes(cyc, pulse, frames)
    briefs = []
    for k in range(0, 26):
        b = brief_for(k, cyc, pulse, frames)
        if b and (not briefs or briefs[-1]["week"] != b["week"]):
            briefs.append(b)
    # latest brief gets the alert digest appended
    if briefs:
        hi = [c for c in changes if c["severity"] == "high"]
        if hi:
            briefs[0]["lines"].append("Watch: " + "; ".join(f"{c['segment']} {c['title'].lower()}" for c in hi[:3]) + ".")
        else:
            briefs[0]["lines"].append("No threshold crossings this week.")
    return {
        "sector_verdicts": verdicts,
        "segment_matrix": matrix,
        "regime_changes": changes,
        "briefs": briefs,
        "top_questions": top_questions,
        "pipeline": pipeline,
    }
