"""Ask the Desk: 24 curated questions in five groups + local search shards.

Cycle Timing / Risk & Divergences / Broker Consensus cards are computed from
this week's numbers (cycle_score, broker_pulse, track_record) by templates.
Fleet & Supply / Cargo & Macro narrative cards are shown only if
data/kb_site/ask_narratives.json exists. Its LLM writer was removed on
2026-12-07 (it needed a paid key that expires), so these groups are empty.

Search shards (data/kb_site/search/*.json) feed the zero-key in-browser
search: library summaries and scored broker statements of the last 3 years.
"""
from __future__ import annotations

import json
import math
import re

import numpy as np
import pandas as pd

from scripts.intel import phase as PH
from scripts.intel.common import (
    SECTORS, SEG_LABEL, SITE, PILLAR_LABEL, dmy, ordinal, plural, r, signed, write_json,
)

CATS = ["Buy or Sell?", "Cycle Timing", "Risk & Divergences", "Broker Consensus", "Fleet & Supply", "Cargo & Macro"]
TIMING = ["capesize", "panamax", "supramax", "handysize", "vlcc", "suezmax", "aframax", "mr_clean", "lng", "vlgc"]
STANCE = {"Overheated": "Reduce / hedge", "Firm": "Hold, trail stops", "Neutral": "Neutral",
          "Soft": "Accumulate watch", "Distress": "Accumulate"}
NARRATIVE_Q = [
    ("s1-orderbook-dry", "Fleet & Supply", "dry_bulk", "How heavy is the dry bulk orderbook?"),
    ("s2-orderbook-tanker-gas", "Fleet & Supply", "tanker", "How heavy are the tanker and gas orderbooks?"),
    ("s3-demolition", "Fleet & Supply", "demolition", "What is happening in ship recycling?"),
    ("s4-sp-prices", "Fleet & Supply", "sp", "Where are second-hand prices heading?"),
    ("s5-newbuild", "Fleet & Supply", "sp", "What are newbuilding prices and contracting doing?"),
    ("c1-iron-ore", "Cargo & Macro", "capesize", "What are iron ore flows doing?"),
    ("c2-coal", "Cargo & Macro", "supramax", "What is coal demand doing for dry bulk?"),
    ("c3-grain", "Cargo & Macro", "panamax", "What are grain flows doing?"),
    ("c4-crude", "Cargo & Macro", "vlcc", "What are crude flows doing for tankers?"),
    ("c5-lng-cargo", "Cargo & Macro", "lng", "What are LNG cargo flows doing?"),
    ("r1-red-sea", "Risk & Divergences", "tanker", "How are Red Sea and Hormuz risks affecting shipping?"),
]


def _pill(label, value):
    return {"label": label, "value": value}


def timing_card(seg, cyc, pulse, track):
    c = cyc["segments"].get(seg)
    if not c:
        return None
    w = pulse["waves"].get(seg, {}).get("latest", {})
    pts = [c["attribution"].split(". ", 1)[-1] if ". " in c["attribution"] else c["attribution"]]
    inf = (w.get("inflection") or {}).get("state")
    if w.get("spot_ma8") is not None:
        pts.append(f"Broker tone 8-week average {signed(w['spot_ma8'])} on the −5 to +5 scale"
                   + (f"; trend: {inf.lower()}" if inf and inf != "Insufficient history" else "") + ".")
    an = c.get("analogues") or []
    if an:
        a = an[0]
        f12 = a["fwd_rate_pct"].get("12w")
        if f12 is not None:
            pts.append(f"Closest historical match: {dmy(a['week'])}; the benchmark moved {signed(f12)}% over the next 12 weeks.")
    risk = None
    if c["peak_risk"]:
        risk = "Momentum is fading while levels and tone stay high: the classic late-cycle setup."
    elif c["zone"] in ("Soft", "Distress"):
        risk = "Bottoms take time; buying early can mean months of weak earnings."
    elif c["divergence_weeks"] >= 3:
        risk = f"Tone and rates have disagreed for {c['divergence_weeks']} weeks."
    verdict = {
        "Overheated": f"{SEG_LABEL[seg]} is stretched: favour selling forward cover or assets over adding exposure.",
        "Firm": f"{SEG_LABEL[seg]} is firm" + (" but showing peak-risk signals: hold existing exposure with tight stops, do not add." if c["peak_risk"] else ": hold exposure, add only on dips."),
        "Neutral": f"{SEG_LABEL[seg]} has no strong cycle edge: be selective.",
        "Soft": f"{SEG_LABEL[seg]} is soft: start a watch list for entries as tone turns.",
        "Distress": f"{SEG_LABEL[seg]} is at distress levels: historically the best time to buy.",
    }[c["zone"]]
    pills = [_pill("Cycle Score", f"{round(c['score'])} / 100"), _pill("Zone", c["zone"]),
             _pill("4-week change", signed(c["chg_4w"])),
             _pill("Pillars active", f"{c['pillars_active']} of {c['pillars_total']}")]
    if c.get("p_peak") is not None:
        pills.append(_pill("Peak probability", f"{round(c['p_peak'] * 100)}%"))
    return {"id": f"timing-{seg}", "category": "Cycle Timing", "segment": seg,
            "question": f"Is now a good time to add {SEG_LABEL[seg]} exposure?",
            "stance": STANCE[c["zone"]], "zone": c["zone"], "verdict": verdict,
            "points": pts[:3], "risk": risk, "pills": pills, "computed": True, "citations": []}


DECISION_KEYS = ["dry_bulk", "tanker", "gas", "container", "capesize", "panamax", "supramax", "handysize",
                 "vlcc", "suezmax", "aframax", "mr_clean", "lng", "vlgc"]
SECTOR_NAME = {"dry_bulk": "dry bulk", "tanker": "tankers", "gas": "gas carriers", "container": "container ships"}

# Decision = evidence, not a rule. Each signal answers the same question
# ("what did the benchmark do over the next 6 months when the market looked
# like this?") from a different angle; the call is the weighted excess over the
# all-weeks base rate, and it only fires when the signals agree and the
# samples are large. Contrarian behaviour (buy low, sell high) shows up here
# only when the history of this segment actually rewards it.
ACTIONS = ["SELL / AVOID", "LEAN AVOID", "HOLD", "LEAN BUY", "BUY"]
PLAYS = {
    "BUY": (["Buy exposure in stages: modern second-hand ships or shares trading below asset value.",
             "Charter ships in on period (1-3 years) while the market still prices weakness.",
             "Size for a drawdown first: the 25th-percentile outcome below is the realistic bad case."],
            ["Wait for broker sentiment to turn positive; it usually lags the turn in rates.",
             "Lock your own ships out on long charters at current rates."]),
    "LEAN BUY": (["Start small positions; add only if the next weeks confirm (score rising, momentum above 50).",
                  "Prefer assets priced below what they currently earn."],
                 ["Commit all capital now; the edge is modest.",
                  "Pay for assets priced off peak earnings."]),
    "HOLD": (["Keep what you own; keep charter cover matched to your book.",
              "Act only on asset-specific value (a ship priced clearly below its earnings power)."],
             ["Buy into a mid-cycle market or sell good ships cheaply: the money is made near the lows and highs."]),
    "LEAN AVOID": (["Trim weaker or older assets into strength.",
                    "Add period cover (fix ships out) to protect earnings."],
                   ["Add new exposure at current prices.",
                    "Order newbuildings or buy resales priced for today's rates."]),
    "SELL / AVOID": (["Sell or hedge: take profits on ships or shares, hedge open exposure with FFAs where available.",
                      "Fix ships out on the longest period charters available."],
                     ["Buy ships or shares here; historically this state led to falling rates.",
                      "Extrapolate today's earnings into asset prices."]),
}


def _pct_word(v):
    return "\u2014" if v is None else ordinal(max(1, min(99, round(v)))) + " percentile"


def _sig(name, d, base, extra=""):
    if not d or d.get("median") is None:
        return None
    return {"signal": name, "detail": extra, "n": d["n"], "median": d["median"], "mean": d.get("mean"),
            "p25": d["p25"], "p75": d["p75"], "up": d["up"],
            "excess": r(d["median"] - base["median"], 1) if base and base.get("median") is not None else None}


def decision_card(key, cyc, pulse, track, rb=None, rp=None):
    c = cyc["segments"].get(key)
    if not c:
        return None
    name = SECTOR_NAME.get(key, c["label"])
    zone, p = c["zone"], c["pillars"]
    ol = c.get("outlook") or {}
    base = (ol.get("base") or {}).get("26w") or {}
    ev = []
    nb = ol.get("neighbours") or {}
    s1 = _sig("Closest historical states", nb.get("26w"), base,
              f"{nb.get('k')} weeks across {nb.get('episodes')} separate episodes ({_my(nb.get('first'))}\u2013{_my(nb.get('last'))}) with the most similar mix of {', '.join(ol.get('pillars_used', [])).lower()}") if nb else None
    zm = ol.get("zone_momentum") or {}
    s2 = _sig(f"{zm.get('zone')} zone, momentum {zm.get('momentum')}", zm.get("26w"), base,
              f"{zm.get('weeks')} weeks across {zm.get('episodes')} episodes") if zm else None
    zr = (c.get("zone_returns") or {}).get(zone) or {}
    s3 = None
    if zr.get("med_26w") is not None:
        s3 = {"signal": f"Any week in the {zone} zone", "detail": f"{zr['weeks']} weeks since 1999", "n": zr["n_26w"],
              "median": zr["med_26w"], "mean": zr["fwd_26w"], "p25": None, "p75": None, "up": zr["up_26w"],
              "excess": r(zr["med_26w"] - base["median"], 1) if base.get("median") is not None else None}
    for s in (s1, s2, s3):
        if s:
            ev.append(s)
    # book rules whose condition holds this week, with their measured record in this segment
    from scripts.intel.rulebook import active_for
    books = active_for(rb or {}, key)
    seen, bx = set(), []
    for b in books:
        t = b.get("test") or {}
        k2 = (b["indicator"], b["condition"])
        if t.get("excess") is None or (b.get("episodes") or 0) < 3 or k2 in seen:
            continue
        seen.add(k2)
        bx.append(t)
    if bx:
        ev.append({"signal": "Tested rules switched on now", "detail": f"{len(bx)} rule(s) from the desk rulebook and the reference books hold this week",
                   "n": int(min(t["n"] for t in bx)), "median": r(float(np.median([t["median"] for t in bx])), 1), "mean": None,
                   "p25": None, "p75": None, "up": None,
                   "excess": r(float(np.mean([t["excess"] for t in bx])), 1)})
    # broker consensus at an extreme (12-week horizon, from the track record)
    w = pulse["waves"].get(key, {}).get("latest", {}) if key in pulse["waves"] else {}
    cx = (track.get("consensus_extremes") or {}).get(key) or {}
    tone_sig = None
    if w.get("spot_ma8") is not None and w.get("p10") is not None:
        side = "below_p10" if w["spot_ma8"] <= w["p10"] else "above_p90" if w["spot_ma8"] >= w["p90"] else None
        e = cx.get(side) if side else None
        if e and e.get("weeks", 0) >= 5 and e.get("avg_12w") is not None:
            tone_sig = {"signal": "Broker consensus " + ("unusually bearish" if side == "below_p10" else "unusually bullish"),
                        "detail": f"{e['weeks']} past weeks, 12-week horizon", "n": e["weeks"], "median": None,
                        "mean": e["avg_12w"], "p25": None, "p75": None, "up": e["share_up"],
                        "excess": r(e["avg_12w"] - cx.get("base_avg_12w", 0), 1), "horizon": "12w"}
            ev.append(tone_sig)
    # combine: weighted excess over base, weights by reliability
    wts = {"Closest": 0.40, "zone,": 0.25, "Any": 0.10, "Tested": 0.15, "Broker": 0.10}
    num = den = 0.0
    ups = []
    for s in ev:
        if s.get("excess") is None:
            continue
        wgt = next((v for k2, v in wts.items() if k2 in s["signal"]), 0.1)
        wgt *= min(1.0, (s["n"] or 0) / 40)
        num += wgt * max(-30.0, min(30.0, s["excess"]))  # one volatile signal cannot dominate
        den += wgt
        if s.get("up") is not None:
            ups.append(s["up"])
    edge = num / den if den else None
    p_up = sum(ups) / len(ups) if ups else None
    if edge is None:
        return None
    signs = [s["excess"] for s in ev if s.get("excess") is not None]
    agree = sum(1 for x in signs if (x > 0) == (edge > 0) and abs(x) >= 2)
    conf = "High" if agree == len(signs) and len(signs) >= 3 and nb.get("episodes", 0) >= 4 else "Medium" if agree >= max(2, len(signs) - 1) else "Low"
    notes = []
    # The cycle phase sets the direction (buy near lows, sell near highs, hold in between);
    # the weekly evidence above only sets how hard to lean (timing). See scripts/intel/phase.py.
    ph = c.get("phase") or {}
    pdir = ph.get("dir", 0)
    action = PH.call_for(pdir, edge)
    if pdir == 1 and action == "LEAN BUY":
        notes.append("Buy zone, but past weeks like this one saw further weakness first: buy in stages.")
    elif pdir == -1 and action == "LEAN AVOID":
        notes.append("Sell zone, but momentum may carry rates higher for a while: sell into strength in stages.")
    elif pdir == 0 and edge is not None and abs(edge) >= 4:
        notes.append(f"Mid-cycle: the weekly evidence leans {'up' if edge > 0 else 'down'} ({signed(edge)} pts over 6 months), "
                     "a trading signal, not a reason to buy or sell ships.")
    mem = PH.SECTORS.get(key) or []
    mdirs = {m: ((cyc["segments"].get(m) or {}).get("phase") or {}).get("dir") for m in mem}
    if any(v == 1 for v in mdirs.values()) and any(v == -1 for v in mdirs.values()):
        conf = "Low"
        notes.insert(0, "Members disagree: " + "; ".join(f"{SEG_LABEL[m]} {PH.ZONE_WORD[v]}" for m, v in mdirs.items() if v is not None)
                     + ". Decide per vessel class, not on the sector average.")
    if c["peak_risk"] and action == "BUY":
        action = "LEAN BUY"
        notes.append("Downgraded one step: peak-risk flag (high levels, fading momentum, tone rolling over).")
    # Calibrate on our own record: how did the phase-led call do in this segment when it
    # is replayed week by week with only the data known at the time (replay.py)?
    record = None
    srec = (((rp or {}).get("segments") or {}).get(key) or {}).get("scorecard", {}).get(action)
    if srec and srec.get("right_pct") is not None:
        sign = 1 if action in ("BUY", "LEAN BUY") else -1
        weak = srec["right_pct"] < 55 or sign * (srec.get("excess_vs_all") or 0) <= 0
        record = {"call": action, "weeks": srec["weeks"], "episodes": srec["episodes"],
                  "right_pct": srec["right_pct"], "excess_vs_all": srec["excess_vs_all"],
                  "median_fwd52": srec.get("median_fwd52"), "reliable": not weak}
        if weak:
            conf = "Low"
    # Is this segment's own record for the phase rule thin or negative? It is the
    # buy-minus-sell 12-month median spread from the phase replay (scorecard._phase)
    # and the number of separate phase episodes (BUY + SELL / AVOID episodes).
    sc = (((rp or {}).get("segments") or {}).get(key) or {}).get("scorecard") or {}
    phrec = sc.get("_phase") or {}
    bm, sm = phrec.get("buy_median_fwd52"), phrec.get("sell_median_fwd52")
    phase_eps = ((sc.get("BUY") or {}).get("episodes") or 0) + ((sc.get("SELL / AVOID") or {}).get("episodes") or 0)
    spread = (bm - sm) if (bm is not None and sm is not None) else None
    if not phrec or spread is None or spread <= 0 or phase_eps < 4:
        conf = "Low"
        notes.append("This segment's own record for the phase rule is thin or negative, so treat the call as low confidence.")
    # Confidence needs separate market episodes, not overlapping weeks.
    eps = [x for x in (nb.get("episodes"), (record or {}).get("episodes")) if x is not None]
    ep = min(eps) if eps else 0
    if ep < 4 and conf != "Low":
        conf = "Low"
        notes.append(f"Only {ep} separate past episodes behind this call, so confidence is low.")
    elif ep < 8 and conf == "High":
        conf = "Medium"
        notes.append(f"Only {ep} separate past episodes behind this call, so confidence is capped at medium.")
    dos, donts = (list(x) for x in PLAYS[action])
    nb26 = nb.get("26w") or {}
    Name = name[:1].upper() + name[1:]
    be = "are" if Name.endswith("s") else "is"   # "Tankers are", "Dry bulk is"
    its = "their" if be == "are" else "its"
    head = {
        "BUY": f"Buy. {Name} {be} in the buy zone of {its} cycle",
        "LEAN BUY": f"Buy in stages. {Name} {be} in the buy zone of {its} cycle, but the near-term evidence still points lower",
        "HOLD": f"Hold. {Name} {be} mid-cycle: not cheap enough to buy, not stretched enough to sell",
        "LEAN AVOID": f"Sell into strength. {Name} {be} in the sell zone of {its} cycle, though momentum may carry rates higher first",
        "SELL / AVOID": f"Sell or avoid. {Name} {be} in the sell zone of {its} cycle",
    }[action]
    zone_rule = {"BUY": "the buy zone starts at heat 35 and holds until heat reaches 50",
                 "SELL / AVOID": "the sell zone starts at heat 75 and holds until heat falls to 65"}.get(action)
    if ph.get("heat") is not None:
        bits = [f"Cycle Score {round(ph['score'])}" if ph.get("score") is not None else None,
                (f"earnings at the {_pct_word(ph['earnings_pct'])} of their history"
                 + (" (Baltic Dirty Tanker Index)" if ph.get("earnings_proxy") else "")) if ph.get("earnings_pct") is not None else None]
        head += (f" (since {_my(ph['since'])}). Cycle heat is {round(ph['heat'])}/100 ({', '.join(b for b in bits if b)})"
                 + (f"; {zone_rule}." if zone_rule else "."))
    else:
        head += "." + (f" {zone_rule[:1].upper()}{zone_rule[1:]}." if zone_rule else "")
    if nb26.get("median") is not None:
        notes.insert(0, f"Timing: the closest past states moved {signed(nb26['median'])}% over the next 6 months "
                        f"(higher in {round(nb26['up'])}% of them) vs {signed(base.get('median'))}% for an average week.")
    pts = []
    lvl, assets, mom = p.get("rate_level"), p.get("asset_values"), p.get("spot_momentum")
    if lvl is not None:
        pts.append(f"Earnings sit at the {_pct_word(lvl)} of the last ten years" + (f", ship values at the {_pct_word(assets)}" if assets is not None else "")
                   + (f", momentum at the {_pct_word(mom)}." if mom is not None else "."))
    if lvl is not None and assets is not None and abs(assets - lvl) >= 20:
        pts.append("Ship prices run ahead of earnings: buyers are already paying for a recovery." if assets > lvl
                   else "Ship prices lag earnings: assets are cheap relative to what they earn today.")
    if tone_sig:
        pts.append(f"{tone_sig['signal']}: in past cases the benchmark moved {signed(tone_sig['mean'])}% over 12 weeks (up {round(tone_sig['up'])}% of the time).")
    elif w.get("spot_ma8") is not None:
        pts.append(f"Broker tone {signed(w['spot_ma8'])} on the \u22125 to +5 scale (8-week average), inside its normal range.")
    mo = c.get("momentum") or {}
    if mo.get("align") in ("against", "held"):
        notes.insert(0, "Momentum: " + mo["text"])
    pts += notes
    risk = None
    if nb26.get("p25") is not None:
        risk = f"Bad case: a quarter of the closest past states saw the benchmark {('fall' if nb26['p25'] < 0 else 'rise only')} {signed(nb26['p25'])}% or worse over 6 months."
    pills = [_pill("Call", action), _pill("Cycle phase", ph.get("phase") or "n/a"), _pill("Confidence", conf), _pill("Look-alike weeks, next 6 months vs normal", f"{signed(edge)} pts"),
             _pill("Cycle Score", f"{round(c['score'])} / 100 \u00b7 {zone}")]
    if mo.get("rate_8w_pct") is not None:
        pills.append(_pill("Momentum, 8 weeks", f"rates {signed(mo['rate_8w_pct'])}%, {mo['align']}"))
    return {"id": f"buy-{key}", "category": "Buy or Sell?", "segment": key,
            "question": f"Is it a good time to buy {name}?", "stance": action, "zone": zone, "action": action,
            "confidence": conf, "edge": r(edge, 1), "p_up": r(p_up, 0) if p_up is not None else None,
            "phase": {k: ph.get(k) for k in ("phase", "dir", "since", "heat", "score", "earnings_pct", "earnings_proxy")} if ph else None,
            "momentum": mo or None,
            "verdict": head, "points": pts[:6], "record": record, "do": dos, "dont": donts, "risk": risk, "pills": pills,
            "evidence": ev, "base_26w": base, "books": books[:8], "horizons": {h: (nb.get(h) or {}) for h in ("13w", "26w", "52w")},
            "computed": True, "citations": []}


def _my(iso):
    if not iso:
        return "?"
    return pd.Timestamp(iso).strftime("%b %Y")


def risk_cards(cyc, pulse):
    segs = {k: v for k, v in cyc["segments"].items() if k in sum(SECTORS.values(), [])}
    pdir = lambda c: (c.get("phase") or {}).get("dir")
    peaks = sorted([s for s, c in segs.items() if pdir(c) == -1], key=lambda s: -((segs[s].get("phase") or {}).get("heat") or 0))
    troughs = sorted([s for s, c in segs.items() if pdir(c) == 1], key=lambda s: (segs[s].get("phase") or {}).get("heat") or 0)
    div = sorted([(s, c["divergence_weeks"]) for s, c in segs.items() if c["divergence_weeks"] >= 3], key=lambda x: -x[1])
    cards = []
    pts = []
    for s in peaks[:5]:
        ph = segs[s]["phase"]
        pts.append(f"{SEG_LABEL[s]}: sell zone since {_my(ph['since'])} (cycle heat {round(ph['heat'])}).")
    for s in troughs[:3]:
        ph = segs[s]["phase"]
        pts.append(f"{SEG_LABEL[s]}: buy zone since {_my(ph['since'])} (cycle heat {round(ph['heat'])}).")
    cards.append({"id": "risk-extremes", "category": "Risk & Divergences", "segment": "all_shipping",
                  "question": "Which segments sit at cycle extremes?",
                  "stance": "Monitor", "verdict": (f"{len(peaks)} segment(s) in the sell zone near a cycle top, {len(troughs)} in the buy zone near a bottom." if (peaks or troughs) else "No segment is in a buy or sell zone this week."),
                  "points": pts[:8] or ["Every segment is mid-cycle."], "risk": None,
                  "pills": [_pill("Sell zone", str(len(peaks))), _pill("Buy zone", str(len(troughs)))],
                  "computed": True, "citations": []})
    dpts = []
    for s, n in div[:4]:
        w = pulse["waves"].get(s, {}).get("latest", {})
        dpts.append(f"{SEG_LABEL[s]}: {n} weeks; tone 8-week {signed(w.get('spot_ma8'))}, rates moving the other way.")
    cards.append({"id": "risk-divergence", "category": "Risk & Divergences", "segment": "all_shipping",
                  "question": "Where do broker tone and rates disagree?",
                  "stance": "Monitor", "verdict": (f"Tone and rates disagree in {len(div)} segment(s)." if div else "Tone and rates agree in every segment this week."),
                  "points": dpts or ["No divergence lasting three weeks or more."],
                  "risk": "A persistent gap usually closes by rates catching up with tone or tone capitulating to rates." if div else None,
                  "pills": [_pill("Segments diverging", str(len(div)))], "computed": True, "citations": []})
    return cards


def consensus_cards(pulse, track):
    lb = pulse.get("leaderboard") or []
    tone = track.get("tone", {})
    cards = []
    if lb:
        bull = [x for x in lb if x["n"] >= 3][-3:][::-1]
        bear = [x for x in lb if x["n"] >= 3][:3]
        cards.append({"id": "brokers-bullish", "category": "Broker Consensus", "segment": "all_shipping",
                      "question": "Which desks are most bullish and most bearish right now?",
                      "stance": "Information", "verdict": (f"Most bullish: {bull[0]['desk']} ({signed(bull[0]['mean_4w'])}). Most bearish: {bear[0]['desk']} ({signed(bear[0]['mean_4w'])})." if bull and bear else "Too few statements this month."),
                      "points": [f"{x['desk']}: {signed(x['mean_4w'])} over 4 weeks ({plural(x['n'], 'statement')}; house average {signed(x['house_mean'])})." for x in bull[:2] + bear[:2]],
                      "risk": "Compare each desk with its own house average: a usually-bullish desk turning neutral is more informative than its absolute score.",
                      "pills": [_pill("Desks this month", str(len(lb)))], "computed": True, "citations": []})
    rows = [x for x in tone.get("by_desk", []) if x["4w"]["n"] >= 30]
    if rows:
        best = sorted(rows, key=lambda x: -(x["4w"]["hit_rate"] or 0))[:3]
        cards.append({"id": "brokers-record", "category": "Broker Consensus", "segment": "all_shipping",
                      "question": "Whose calls have been right?",
                      "stance": "Information",
                      "verdict": f"{best[0]['desk']} leads on 4-week direction: {round(best[0]['4w']['hit_rate'] * 100, 1)}% of {best[0]['4w']['n']} calls (random = 50%).",
                      "points": [f"{x['desk']}: {round(x['4w']['hit_rate'] * 100, 1)}% (95% range {round(x['4w']['ci_low'] * 100)}–{round(x['4w']['ci_high'] * 100)}%), {x['classification'].lower()}." for x in best],
                      "risk": "Hit rates on fewer than 30 calls are not shown; ranges that include 50% are not proven skill.",
                      "pills": [_pill("Desks scored", str(len(rows)))], "computed": True, "citations": []})
    em = (pulse.get("themes") or {}).get("emerging") or []
    rc = (pulse.get("themes") or {}).get("receding") or []
    if em or rc:
        cards.append({"id": "brokers-themes", "category": "Broker Consensus", "segment": "all_shipping",
                      "question": "What are brokers talking about more, and less, than usual?",
                      "stance": "Information",
                      "verdict": ("Rising: " + ", ".join(e["term"] for e in em[:3]) + ".") if em else "No new themes this month.",
                      "points": ([f"“{e['term']}” in {e['recent_share']}% of recent statements vs {e['base_share']}% in the prior year." for e in em[:2]]
                                 + [f"Fading: “{x['term']}” ({x['recent_share']}% vs {x['base_share']}%)." for x in rc[:1]]),
                      "risk": None, "pills": [], "computed": True, "citations": []})
    cards_inf = []
    for s, w in pulse["waves"].items():
        inf = w["latest"].get("inflection", {})
        if inf.get("code") in ("turn_up", "roll_over", "rising", "declining"):
            cards_inf.append(f"{w['label']}: {inf['state'].lower()} (8-week tone {signed(w['latest']['spot_ma8'])}).")
    cards.append({"id": "brokers-shift", "category": "Broker Consensus", "segment": "all_shipping",
                  "question": "Where is broker tone turning?",
                  "stance": "Information",
                  "verdict": (f"Tone is moving in {len(cards_inf)} segment(s)." if cards_inf else "Tone is flat across segments."),
                  "points": cards_inf[:4], "risk": None, "pills": [], "computed": True, "citations": []})
    return cards


_NUM = re.compile(r"\d[\d,]*\.?\d*")


def narrative_cards(desk: dict, narr: dict):
    out = []
    old = {q["id"]: q for q in desk.get("questions", [])}
    for qid, cat, seg, question in NARRATIVE_Q:
        n = narr.get(qid)
        if not n or not n.get("verdict"):
            continue
        out.append({"id": qid, "category": cat, "segment": seg, "question": question,
                    "stance": n.get("stance") or "Information", "verdict": n["verdict"],
                    "points": n.get("points", [])[:3], "risk": n.get("risk"),
                    "pills": [], "computed": False, "as_of": n.get("as_of"),
                    "citations": n.get("citations", [])})
    return out


def search_shards(units: pd.DataFrame, library: dict) -> dict:
    lib_docs = []
    for p in library["publishers"]:
        f = SITE / "library_pub" / f"{p['slug']}.json"
        if not f.exists():
            continue
        for it in json.load(open(f, encoding="utf-8"))["issues"]:
            if not it.get("summary"):
                continue
            lib_docs.append({"t": it["title"], "p": p["name"], "d": it["date"],
                             "x": (it["summary"] + " " + " ".join(it.get("points") or []))[:900],
                             "u": it.get("md")})
    write_json("search/library.json", {"kind": "report summaries", "docs": lib_docs})
    # every year gets its own shard; the page loads the latest two by default and
    # the rest only when "Search all years" is asked for
    u = units[units.tier <= 3].sort_values("published", ascending=False)
    shards = {}
    for yr, g in u.groupby(u.published.dt.year):
        docs = [{"p": x.desk, "s": SEG_LABEL.get(x.seg, x.seg), "d": x.published.strftime("%Y-%m-%d"),
                 "x": re.sub(r"\s+", " ", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", x.text))[:700],
                 "v": None if pd.isna(x.spot) else int(x.spot)} for x in g.itertuples()]
        name = f"search/voice_{yr}.json"
        write_json(name, {"kind": "broker statements", "year": int(yr), "docs": docs})
        shards[str(yr)] = {"file": name, "docs": len(docs)}
    return {"library": {"file": "search/library.json", "docs": len(lib_docs)}, "voice": shards}



def _align_timing(timing, calls):
    """The timing card states the same call as the buy-or-sell card: the cycle phase sets it."""
    for t in timing:
        d = calls.get(t["segment"])
        if not d:
            continue
        a, name = d["action"], SEG_LABEL[t["segment"]]
        ph = d.get("phase") or {}
        heat = f" (cycle heat {round(ph['heat'])}/100)" if ph.get("heat") is not None else ""
        since = f", since {_my(ph['since'])}" if ph.get("since") else ""
        timing_txt = f"; past look-alike weeks moved {signed(d['edge'])} pts vs an average week over 6 months" if d.get("edge") is not None else ""
        t["points"] = [f"Buy-or-sell call: {a} (cycle phase: {ph.get('phase', 'n/a')}{since}{timing_txt})."] + t["points"][:2]
        t["verdict"] = {
            "BUY": f"{name} is in its buy zone{heat}: buy in stages.",
            "LEAN BUY": f"{name} is in its buy zone{heat}, but the near-term evidence still points lower: buy slowly, in stages.",
            "HOLD": f"{name} is mid-cycle{heat}: hold what you own, no new buying or selling.",
            "LEAN AVOID": f"{name} is in its sell zone{heat}, but momentum may carry rates higher first: sell into strength, in stages.",
            "SELL / AVOID": f"{name} is in its sell zone{heat}: sell into strength, do not add.",
        }[a]
        t["stance"] = ph.get("stance") or t["stance"]

def build(cyc, pulse, track, units, library, rb=None, rp=None) -> dict:
    desk = json.load(open(SITE / "desk.json", encoding="utf-8")) if (SITE / "desk.json").exists() else {}
    narr_p = SITE / "ask_narratives.json"
    narr = json.load(open(narr_p, encoding="utf-8")).get("items", {}) if narr_p.exists() else {}
    cards = [c for c in (decision_card(k, cyc, pulse, track, rb or {}, rp) for k in DECISION_KEYS) if c]
    timing = [c for c in (timing_card(s, cyc, pulse, track) for s in TIMING) if c]
    _align_timing(timing, {c["segment"]: c for c in cards})
    cards += timing
    cards += risk_cards(cyc, pulse)
    cards += consensus_cards(pulse, track)
    cards += narrative_cards(desk, narr)
    cards.sort(key=lambda c: CATS.index(c["category"]))
    shards = search_shards(units, library)
    return {"categories": CATS, "questions": cards, "search": shards}
