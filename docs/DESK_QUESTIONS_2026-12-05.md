# Desk Questions — 2026-12-05 (W9)

Is now a good time to buy Capesize / dry bulk / tankers / BDRY?

Answer built from `data/kb_site/cycle.json` (Cycle Compass, walk-forward) and
`data/kb_site/health.json` (Market Health Score v2). Every number below is read
from those files; `generated_utc` on cycle.json is 2026-12-04 19:22.

## Quick verdict

| Ask | Verdict | Why |
|---|---|---|
| Capesize (FFA/rate exposure) | **Not a fresh buy — Distribute zone** | P(peak) 0.60, rate_level 95.8th pctile, term structure 86.8th. Contrarian value already spent; historical fwd 6m after capesize distribute signals is negative for BDRY. |
| Dry bulk (overall) | **Hold** | Composite score 59 Neutral, P(peak) 0.57. Mid-cycle; not cheap, not extreme. |
| Tankers (VLCC/Suezmax/Aframa x) | **Hold / late-cycle** | Composite 78.9 Firm, rate_level 98.1th pctile, asset_values 99.7th. Aframax score 84.3 Expansion, +17.7 4w. All time-high asset values = poor reward/risk. |
| BDRY (ETF) | **Do not chase; late-cycle** | Price 14.29 = 66th pctile of its 2018+ range, +54% over 1y, +116% over 2y. Dry-bulk Distribute signals historically precede BDRY 6m underperformance (median −21.9% capesize / −1.4% dry_bulk). |

Full reasoning below, with the honest limits.

## Cycle Compass zones (current, from cycle.json)

| segment | zone | P(trough) | P(peak) | top drivers |
|---|---|---|---|---|
| capesize | **Distribute** | 0.399 | **0.601** | positioning low, rate_level high, bdry_prem low |
| panamax | Hold | 0.466 | 0.534 | positioning low, bdry_prem low, tc_spread high |
| supramax | Hold | 0.460 | 0.540 | positioning low, bdry_prem low, rate_level high |
| handysize | Hold | 0.483 | 0.517 | positioning low, bdry_prem low, rate_level high |
| **dry_bulk** | Hold | 0.428 | 0.572 | positioning low, bdry_prem low, rate_level high |
| vlcc | Hold | 0.409 | 0.591 | positioning low, newbuild high, rate_level high |
| suezmax | Hold | 0.412 | 0.588 | d2mom low, mom26 high, mom52 high |
| aframax | Hold | 0.575 | 0.425 | mom13 high, mom52 high, mom26 high |
| mr_clean | Hold | 0.461 | 0.539 | mom52 high, mom13 high, mom26 high |
| **tanker** | Hold | 0.408 | 0.592 | rate_level high, mom52 high, positioning low |
| lng | **Accumulate** | **0.648** | 0.352 | positioning low, score low, rate_level low |
| vlgc | Hold | 0.403 | 0.597 | mom52 high, rate_level high, score high |
| gas | Hold | 0.580 | 0.420 | positioning low, score low, mom52 high |
| **container** | **Distribute** | 0.397 | **0.603** | mom52 high, d2mom low, rate_level high |
| all_shipping | Hold | 0.442 | 0.558 | positioning low, rate_level high, bdry_prem low |

## Is now a good time to buy Capesize?

**No — the cycle model says Distribute.** P(peak) = 0.601 is the only dry segment
above the 0.60 alert line, with rate_level at the 95.8th percentile of 10y and
term structure at the 86.8th. Positioning is low (0.2), which is the one mild
contrarian-positive, but it is dominated by rate level and curve.

Walk-forward history is mixed-to-bearish after Distribute signals:
- fwd 6m rate after capesize Distribute signals, since 2010: avg −1.4%. But the
  *recent* run (2025-11 → 2026-05) was +7.6% to +32.6% — the signal fired into a
  rising market and was wrong for rate continuation.
- fwd 6m **BDRY** after capesize Distribute signals: median **−21.9%** (n=23).

Honest caveat: the rate-forward-return signal is weak (dry bulk is roughly
momentum-neutral at 13w; rho13 = −0.069 for capesize). The model is far better at
calling BDRY pullbacks than at calling rate direction. Do not use capesize
Distribute as a rate short; do use it as "don't add dry-bulk ETF exposure here".

The last genuine accumulation window for capesize was 2016-04-22 (fwd 6m +5.4%,
fwd 12m +68.7%) — the model has fired 12 trough signals since 1982 but only 10
accumulate signals since 2010; they cluster at real lows.

## Is now a good time to buy dry bulk (overall)?

**Hold — not a fresh buy, not yet a sell.** Dry Bulk composite score 59.0
(Neutral), P(peak) 0.572. Rate_level 87.7th pctile, term structure 73.2nd.
BDRY premium/discount is low (a mild positive: the ETF is not in a froth premium).

The composite's rate fwd-6m after Distribute is actually **+7.3%** (n=34) and
after Accumulate −7.0% (n=12) — i.e. for the *composite* the signal is inverted
(mean-reversion in rates means high levels → falls, but the composite history is
small and dominated by 2025-26). This is a warning, not a forecast: the composite
level signal is weak. Trust the capesize/segment level, not the composite.

BDRY context: price 14.29 (2026-12-03 close), 66th percentile of its full
2018+ range (min 3.9, max 41.5). +54.2% over 1y, +115.9% over 2y. It is not
cheap.

## Is now a good time to buy tankers?

**No fresh entry — late-cycle Hold.** Tanker composite 78.9 (Firm), rate_level
98.1st percentile, asset_values 99.7th. The 2026 tanker rally is the defining
feature: aframax peaked 2026-03-27 at +316.8% from 13w earlier then fell −79.3%
into 2026-06-26; mr_clean peaked 2026-04-24 (+156.4%) then −38.5%. The model
labelled both legs as peaks, but the tanker fwd-6m after Distribute (avg +66.1%)
looks great *because* those Distribute signals fired in Oct 2025–May 2026, i.e.
into the rally, and were wrong on rate direction. Treat that number as an
artifact of one regime, not a track record.

Asset values at 99.7th percentile (aframax 99.8, VLCC ~99) mean you are buying
secondhand tonnage at cycle highs — the historical setup for the worst
recovery-risk. The one constructive tanker reading is that aframax P(trough) is
elevated at 0.575 (score 84.3 Expansion, but a pullback setup), so a deep
correction would be the accumulation window, not current levels.

## Is now a good time to buy BDRY?

**Not on these numbers.** BDRY at 14.29 is in the upper third of its history
(66th pctile), up 54% in a year. Cycle Compass on dry bulk is Hold with P(peak)
0.57, and capesize is Distribute (P(peak) 0.60) — the model's dry-bulk Distribute
signals historically precede BDRY 6m median **−21.9%** (capesize) / −1.4%
(dry_bulk) / −29.5% (handysize). The BDRY premium is low (not the negative).

If you want dry-bulk exposure, the model says wait for a trough signal:
the historical Accumulate windows (2016-04, 2020-05, 2022-12) were the entries.
Today is not one.

## What about the contrarian plays (LNG / container)?

The two Distribute / Accumulate extremes outside dry bulk:
- **LNG — Accumulate.** P(trough) 0.648, score 6.4 (Distress), rate_level 1.7th
  pctile. LNG spot collapsed to ~$5k/day (bottom 1.3% of all-time). Walk-forward:
  fwd 6m after LNG Accumulate avg **+210%**, after Distribute −53.6%. This is the
  clearest mean-reversion buy in the whole model.
- **Container — Distribute.** P(peak) 0.603, score 62 Neutral, rate_level 70.1st,
  mom52 high, d2mom negative (momentum rolling over). Fwd 6m after container
  Distribute historically negative; hold off adding box exposure.

## Honest limits of this answer

1. **Desk-answer text is my synthesis of cycle.json/health.json numbers, not a
   model output.** The numbers are real; the prose is interpretation.
2. **Dry-bulk rate-direction signal is weak** (rho13 near 0; composite fwd-return
   after Distribute is even positive). The Cycle Compass is much more reliable on
   *BDRY/ETF* and on *gas/tanker* mean-reversion than on dry rate continuation.
3. **Asset-values and demand pillars are partly n/a** (asset_values present only
   for tanker; demand_flow/supply/broker_sentiment null at the latest date because
   the underlying series end earlier). Scores shown above are reweighted across
   available pillars only.
4. Cycle Compass is z-blend for every segment today (no segment has ≥15 distinct
   troughs AND peaks, so the logistic-regression branch is not used). It is an
   explainable rule-based score, walk-forward, with 0.5–3.0 false alarms/yr.

## Files / reproduction

- `data/kb_site/cycle.json` — zones, P(trough)/P(peak), drivers, turning points,
  walk-forward backtest with fwd 6/12m after signals and BDRY fwd returns.
- `data/kb_site/health.json` — segment scores, regimes, per-pillar percentiles.
- Regenerate: `python scripts/health/build_health.py` →
  `python scripts/health/backtest.py` → `python scripts/health/cycle.py`.
- BDRY price: `data/etf/bdry_liquidity.csv` (close, 2018→2026-12-03).
