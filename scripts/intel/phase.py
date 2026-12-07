"""Cycle phase: buy near the lows, sell near the highs, hold in between.

Shipping is a cycle business. Owners make money buying when earnings are terrible
and selling when they are great, not by trading week to week. The phase turns that
rule into a signal:

    heat = average of (Cycle Score, earnings percentile)

* Cycle Score: the 0-100 composite (rates, momentum, assets, demand, broker tone).
* Earnings percentile: where the 8-week average rate sits against the trailing
  20 years up to that week (needs 3 years of history). A 20-year window keeps the
  1970s-90s monthly era from making modern lows look mid-cycle. Crude tankers use
  the Baltic Dirty Tanker Index (2007+) because the route rates only start in
  2018, which made the 2021 tanker bottom look ordinary.

Phase rule (hysteresis, so it does not flip on noise):
    Accumulate          enter when heat <= 35, leave when heat >= 50
    Sell into strength  enter when heat >= 75, leave when heat <= 65
    Hold                everything else
    Also enter Sell when earnings are in the top 5% of the trailing 10 years and
    mean(Cycle Score, that percentile) >= 60 (catches fast spikes such as
    Capesize Oct-2021 that the 20-year percentile is too slow for; tested on
    pre-2015 data and 2015-2026: out-of-sample spread and wrong-way share unchanged).
    A phase must last at least 13 weeks before it can change.

Trend confirmation (added 2026-12-08, after the 2025-26 tanker rally): a new Sell
needs the 8-week average rate to be no higher than 8 weeks earlier (the rise has
stalled), and a new Accumulate needs it to be no lower (the fall has stopped).
Cheap stays cheap and dear stays dear for longer than a level rule expects, so a
level-only rule sold crude tankers from Oct-2025 straight into a record rally.
Chosen on pre-2015 data only. Every lookback from 4 to 13 weeks helped; 8 is the
middle of that range, not the best-scoring point. Ten segments, one-year rate move
after Accumulate minus after Sell: train (pre-2015) +0.42 -> +0.61 log points; test
(2015-2026) +0.63 -> +0.84; Sell weeks followed by a 30%+ rise: 13% -> 4% out of sample.

How the thresholds were chosen: 2,160 combinations (4 heat signals x thresholds x
minimum stay) were scored on data before 2015 and checked on 2015-2026. This rule
ranked in the top group on both, beat the old weekly card in every segment out of
sample, and caught the most turns. Scored on 10 segments, 1999-2026: one-year rate
move after Accumulate weeks minus after Sell weeks was about +0.69 log points out of
sample (old weekly card +0.18), with about 1.6 phase changes a year (card about 10).
Everything is point-in-time: every input at week t uses only data up to t.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

RULE = {"buy_in": 35, "buy_out": 50, "sell_in": 75, "sell_out": 65, "dwell": 13}
NAMES = {1: "Accumulate", 0: "Hold", -1: "Sell into strength"}
STANCE = {1: "Buy in stages", 0: "Hold: no new buying or selling", -1: "Sell into strength"}
ZONE_WORD = {1: "buy zone", 0: "mid-cycle", -1: "sell zone"}
LONG_PROXY = {"vlcc": "bdti", "suezmax": "bdti", "aframax": "bdti"}
SECTORS = {"dry_bulk": ["capesize", "panamax", "supramax", "handysize"],
           "tanker": ["vlcc", "suezmax", "aframax", "mr_clean"],
           "gas": ["lng", "vlgc"]}
MIN_HIST = 156
WINDOW = 1040  # 20 years of weeks: trailing window for the earnings percentile
PEAK = {"window": 520, "pct": 95, "heat": 60}  # 10-year earnings-percentile Sell override
CONFIRM = 8  # weeks: trend confirmation lookback for new Sell / Accumulate phases


def _weekly(s: pd.Series) -> pd.Series:
    s = s.dropna()
    return s.resample("W-FRI").last().dropna() if len(s) else s


def earnings_pct(rate: pd.Series, window: int = WINDOW) -> pd.Series:
    """Percentile of the 8-week average rate against the trailing window (default 20 years; point-in-time)."""
    w = rate.dropna().resample("W-FRI").last().ffill(limit=6).dropna()
    r8 = w.rolling(8, min_periods=4).mean()
    vals = r8.values
    out = np.full(len(vals), np.nan)
    for i in range(len(vals)):
        v = vals[i]
        if v != v:
            continue
        h = vals[max(0, i - window + 1):i + 1]
        h = h[~np.isnan(h)]
        if len(h) >= MIN_HIST:
            out[i] = (h < v).sum() / len(h) * 100
    return pd.Series(out, index=r8.index)


_BDTI = None


def long_rate(seg: str, rates: dict) -> pd.Series | None:
    global _BDTI
    if LONG_PROXY.get(seg) == "bdti":
        if _BDTI is None:
            from scripts.health import loaders as L
            _BDTI = _weekly(L.dirtytanker())
        return _BDTI
    r = rates.get(seg)
    return _weekly(r).ffill(limit=6) if r is not None else None


def heat(seg: str, scored: dict, rates: dict) -> pd.Series | None:
    """Average of Cycle Score and earnings percentile, weekly. Sectors average their members."""
    if seg in SECTORS:
        parts = [h for h in (heat(m, scored, rates) for m in SECTORS[seg]) if h is not None]
        return pd.concat(parts, axis=1).ffill(limit=3).mean(axis=1).dropna() if parts else None
    df = scored.get(seg)
    score = df["score"].dropna() if df is not None and "score" in df else None
    lr = long_rate(seg, rates)
    ep = earnings_pct(lr) if lr is not None and len(lr) else None
    if score is None and ep is None:
        return None
    idx = (score.index if score is not None else pd.DatetimeIndex([])).union(ep.dropna().index if ep is not None else [])
    cols = [x.reindex(idx).ffill(limit=2) for x in (score, ep) if x is not None]
    return pd.concat(cols, axis=1).mean(axis=1, skipna=True).dropna()


def peak_trigger(seg: str, scored: dict, rates: dict, h: pd.Series) -> pd.Series | None:
    """Weeks where earnings sit in the top 5% of the trailing 10 years and the
    average of (Cycle Score, that percentile) is >= 60. The 20-year percentile is
    slow at cycle tops (Capesize Oct-2021: heat 72.8, under the 75 Sell line).
    Segments only; sectors follow their heat."""
    if seg in SECTORS:
        return None
    lr = long_rate(seg, rates)
    if lr is None or not len(lr):
        return None
    ep = earnings_pct(lr, PEAK["window"]).reindex(h.index).ffill(limit=2)
    df = scored.get(seg)
    sc = df["score"].reindex(h.index).ffill(limit=2) if df is not None and "score" in df else None
    mix = pd.concat([x for x in (sc, ep) if x is not None], axis=1).mean(axis=1, skipna=True)
    return (ep >= PEAK["pct"]) & (mix >= PEAK["heat"])


def _rate8(seg: str, rates: dict) -> pd.Series | None:
    lr = long_rate(seg, rates)
    if lr is None or not len(lr):
        return None
    w = lr.dropna().resample("W-FRI").last().ffill(limit=6)
    return w.where(w > 0).rolling(8, min_periods=4).mean()


def trend_ok(seg: str, rates: dict, idx: pd.DatetimeIndex) -> tuple[pd.Series, pd.Series]:
    """(sell_ok, buy_ok) per week: the 8-week average rate has stopped rising / falling
    versus CONFIRM weeks earlier. Sectors need a majority of their members. Unknown = allowed."""
    members = SECTORS.get(seg, [seg])
    sells, buys = [], []
    for m in members:
        r8 = _rate8(m, rates)
        if r8 is None:
            continue
        prev = r8.shift(CONFIRM)
        known = r8.notna() & prev.notna()
        sells.append(((r8 <= prev) | ~known).astype(float).reindex(idx).ffill(limit=2))
        buys.append(((r8 >= prev) | ~known).astype(float).reindex(idx).ffill(limit=2))
    if not sells:
        allow = pd.Series(True, index=idx)
        return allow, allow
    s = pd.concat(sells, axis=1).mean(axis=1).fillna(1.0) >= 0.5
    b = pd.concat(buys, axis=1).mean(axis=1).fillna(1.0) >= 0.5
    return s, b


def phases(seg: str, scored: dict, rates: dict, h: pd.Series) -> pd.Series:
    """The full rule for one segment or sector: heat bands, 10-year peak override, trend confirmation."""
    so, bo = trend_ok(seg, rates, h.index)
    return track(h, peak_trigger(seg, scored, rates, h), so, bo)


def track(h: pd.Series, peak: pd.Series | None = None, sell_ok: pd.Series | None = None,
          buy_ok: pd.Series | None = None) -> pd.Series:
    """Phase per week: 1 Accumulate, 0 Hold, -1 Sell into strength.
    `peak` (optional, aligned to h): weeks that also enter Sell under the
    10-year earnings override; the 13-week minimum stay still applies.
    `sell_ok` / `buy_ok` (optional): a new Sell / Accumulate is only entered on weeks
    where these are True (trend confirmation); leaving a phase is never blocked."""
    a, b, c, e, dwell = (RULE[k] for k in ("buy_in", "buy_out", "sell_in", "sell_out", "dwell"))
    out = np.zeros(len(h), dtype=int)
    state = since = 0
    pk = peak.reindex(h.index).fillna(False).values if peak is not None else None
    so = sell_ok.reindex(h.index).fillna(True).values if sell_ok is not None else None
    bo = buy_ok.reindex(h.index).fillna(True).values if buy_ok is not None else None
    for i, v in enumerate(h.values):
        since += 1
        new = state
        if state == 0:
            new = 1 if v <= a else -1 if v >= c else 0
        elif state == 1 and v >= b:
            new = -1 if v >= c else 0
        elif state == -1 and v <= e:
            new = 1 if v <= a else 0
        if pk is not None and pk[i] and state >= 0 and new >= 0:
            new = -1
        if new == -1 and state != -1 and so is not None and not so[i]:
            new = state
        if new == 1 and state != 1 and bo is not None and not bo[i]:
            new = state
        if new != state and since >= dwell:
            state, since = new, 0
        out[i] = state
    return pd.Series(out, index=h.index)


def call_for(phase: int, edge: float | None) -> str:
    """The phase alone sets the call. The weekly evidence did not add skill to the
    strength split in replay (LEAN BUY beat BUY), so it is shown as context only."""
    if phase == 1:
        return "BUY"
    if phase == -1:
        return "SELL / AVOID"
    return "HOLD"


def summary(seg: str, scored: dict, rates: dict) -> dict | None:
    """Current phase, when it started, the heat inputs and the rule's own record in this segment."""
    h = heat(seg, scored, rates)
    if h is None or len(h) < 52:
        return None
    pk = peak_trigger(seg, scored, rates, h)
    so, bo = trend_ok(seg, rates, h.index)
    p = track(h, pk, so, bo)
    now = int(p.iloc[-1])
    start = p.index[-1]
    for d, v in zip(p.index[::-1], p.values[::-1]):
        if v != now:
            break
        start = d
    changes = p[p != p.shift()]
    lr = long_rate(seg, rates) if seg not in SECTORS else None
    h0 = float(h.loc[start])
    pk0 = bool(pk.reindex(h.index).fillna(False).loc[start]) if pk is not None else False
    if now == -1:
        reason = ("heat reached %d (sell line 75)" % round(h0) if h0 >= RULE["sell_in"] else
                  "earnings in the top 5%% of the last 10 years (heat %d)" % round(h0) if pk0 else
                  "heat crossed 75 earlier; the 13-week minimum stay delayed the switch")
    elif now == 1:
        reason = ("heat fell to %d (buy line 35)" % round(h0) if h0 <= RULE["buy_in"] else
                  "heat fell under 35 earlier; the 13-week minimum stay delayed the switch")
    else:
        reason = "heat between the buy and sell lines"
        hn = float(h.iloc[-1])
        if hn >= RULE["sell_in"]:
            reason = "rates are high but still rising: the rule waits for the rise to stall before selling"
        elif hn <= RULE["buy_in"]:
            reason = "rates are low but still falling: the rule waits for the fall to stop before buying"
    trend = None
    r8 = _rate8(seg, rates) if seg not in SECTORS else None
    if r8 is not None and len(r8.dropna()) > CONFIRM:
        r = r8.dropna()
        trend = round(float((r.iloc[-1] / r.iloc[-1 - CONFIRM] - 1) * 100), 1)
    ep10 = None
    if lr is not None and len(lr):
        e10 = earnings_pct(lr, PEAK["window"]).reindex(h.index).ffill(limit=2)
        ep10 = round(float(e10.iloc[-1]), 0) if e10.iloc[-1] == e10.iloc[-1] else None
    ep = earnings_pct(lr).reindex(h.index).ffill(limit=2) if lr is not None else None
    df = scored.get(seg)
    sc = df["score"].reindex(h.index).ffill(limit=2) if df is not None and "score" in df else None
    return {"phase": NAMES[now], "dir": now, "stance": STANCE[now], "since": start.strftime("%Y-%m-%d"),
            "weeks_in": int((p.index[-1] - start).days // 7) + 1,
            "heat": round(float(h.iloc[-1]), 1),
            "reason": reason, "earnings_pct_10y": ep10,
            "earnings_pct": round(float(ep.iloc[-1]), 0) if ep is not None and ep.iloc[-1] == ep.iloc[-1] else None,
            "score": round(float(sc.iloc[-1]), 1) if sc is not None and sc.iloc[-1] == sc.iloc[-1] else None,
            "earnings_proxy": "Baltic Dirty Tanker Index" if LONG_PROXY.get(seg) == "bdti" else None,
            "history_from": h.index[0].strftime("%Y-%m-%d"),
            "changes": [{"week": d.strftime("%Y-%m-%d"), "phase": NAMES[int(v)]} for d, v in changes.items()][-12:],
            "trend_8w_pct": trend,
            "rule": dict(RULE, peak_10y_pct=PEAK["pct"], peak_min_heat=PEAK["heat"], confirm_weeks=CONFIRM)}


FLAT_PCT = 2.0     # |8-week rate change| under this reads as flat
TONE_STEP = 0.3    # change in 8-week broker tone (-5..+5 scale) that reads as a move
SPARK = 26         # weeks shown in the sparklines


def momentum(seg: str, rates: dict, frames: dict, ph: dict | None) -> dict | None:
    """Momentum next to the call: the 8-week average rate versus CONFIRM weeks earlier (the
    same input as the trend-confirmation gate), the broker-tone trend, and whether momentum
    runs with or against the current phase. Display only: the call itself comes from track()."""
    members = SECTORS.get(seg, [seg])
    pcts, idx_lines, gate_sell, gate_buy = [], [], [], []
    for m in members:
        r8 = _rate8(m, rates)
        if r8 is None:
            continue
        r = r8.dropna()
        if len(r) <= CONFIRM:
            continue
        now, prev = float(r.iloc[-1]), float(r.iloc[-1 - CONFIRM])
        pcts.append((now / prev - 1) * 100)
        gate_sell.append(now <= prev)
        gate_buy.append(now >= prev)
        tail = r.iloc[-SPARK:]
        idx_lines.append((tail / float(tail.iloc[0]) * 100).reset_index(drop=True))
    tones, tone_lines = [], []
    for m in members:
        fr = frames.get(m)
        if fr is None or "spot_ma8" not in fr:
            continue
        t = fr["spot_ma8"].dropna()
        if len(t) <= CONFIRM:
            continue
        tones.append((float(t.iloc[-1]), float(t.iloc[-1] - t.iloc[-1 - CONFIRM])))
        tone_lines.append(t.iloc[-SPARK:].reset_index(drop=True))
    if not pcts and not tones:
        return None
    out: dict = {"weeks": CONFIRM}
    if pcts:
        pct = float(np.median(pcts))
        rdir = "rising" if pct >= FLAT_PCT else "falling" if pct <= -FLAT_PCT else "flat"
        out.update(rate_8w_pct=round(pct, 1), rate_dir=rdir,
                   rate_spark=[round(float(v), 1) for v in pd.concat(idx_lines, axis=1).mean(axis=1)],
                   sell_gate_open=bool(np.mean(gate_sell) >= 0.5), buy_gate_open=bool(np.mean(gate_buy) >= 0.5))
    else:
        rdir = None
    if tones:
        tn = float(np.mean([a for a, _ in tones]))
        td = float(np.mean([b for _, b in tones]))
        out.update(tone_ma8=round(tn, 2), tone_8w_chg=round(td, 2),
                   tone_dir="improving" if td >= TONE_STEP else "weakening" if td <= -TONE_STEP else "steady",
                   tone_spark=[round(float(v), 2) for v in pd.concat(tone_lines, axis=1).mean(axis=1)])
    d = (ph or {}).get("dir", 0)
    heat = (ph or {}).get("heat")
    pc = out.get("rate_8w_pct")
    pcs = f"{pc:+.1f}% in {CONFIRM} weeks" if pc is not None else ""
    if rdir is None:
        align, text = "neutral", "No rate history for a trend read."
    elif d == -1:
        if rdir == "rising":
            align, text = "against", f"Sell call, but rates are still rising ({pcs}): sell in stages, no rush."
        elif rdir == "falling":
            align, text = "with", f"Rates are rolling over ({pcs}): momentum confirms the sell."
        else:
            align, text = "with", f"Rates have stalled ({pcs}): momentum no longer argues against the sell."
    elif d == 1:
        if rdir == "falling":
            align, text = "against", f"Buy call, but rates are still falling ({pcs}): buy in stages."
        elif rdir == "rising":
            align, text = "with", f"Rates are turning up ({pcs}): momentum confirms the buy."
        else:
            align, text = "with", f"Rates have stopped falling ({pcs}): momentum no longer argues against the buy."
    else:
        if heat is not None and heat >= RULE["sell_in"] and not out.get("sell_gate_open", True):
            align, text = "held", f"Sell held back: heat {round(heat)} is in the sell zone but rates are still rising ({pcs}). The sell triggers once the rise stalls."
        elif heat is not None and heat <= RULE["buy_in"] and not out.get("buy_gate_open", True):
            align, text = "held", f"Buy held back: heat {round(heat)} is in the buy zone but rates are still falling ({pcs}). The buy triggers once the fall stops."
        else:
            align, text = "neutral", f"Rates {rdir} ({pcs}); mid-cycle, so momentum does not change the call."
    tdir = out.get("tone_dir")
    if tdir and tdir != "steady":
        text += f" Broker tone {tdir} ({out['tone_8w_chg']:+.2f} over {CONFIRM} weeks)."
    out.update(align=align, text=text)
    return out
