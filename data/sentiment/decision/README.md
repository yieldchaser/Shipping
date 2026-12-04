# data/sentiment/decision — AMD decision-model layer (W12)

Per-unit and per-week sentiment produced by AMD Token Lab's decision models
(`/v1/systemone`: d3 / d3-flash / Clef). These are NOT chat-model labels; they
are structured single-call scores with calibrated probabilities.

## Schema

### unit_decisions.parquet (one row per text_hash × score)
| column | type | meaning |
|---|---|---|
| `text_hash` | str | sha1 of the unit text (join key to `units.parquet.gz` / `scores.parquet.gz`) |
| `source` | str | broker source display name (e.g. `Fearnleys`, `Baltic Exchange`) |
| `issue_date` | str | YYYY-MM-DD of the unit's issue |
| `segment` | str | Capesize, Panamax, Supramax, Handysize, VLCC, Suezmax, Aframax, MR/LR1, LNG, LPG, Containers, S&P, Demolition/Scrap |
| `model` | str | decision model used (`d3` default, `d3-flash` fallback) |
| `p_bull` | float | P(tone=bullish) from the choice question (0..1) |
| `p_neu` | float | P(tone=neutral) |
| `p_bear` | float | P(tone=bearish) |
| `score_exp` | float | expected 5-level score (0 very bearish .. 4 very bullish) |
| `p_bottom` | float | P(text suggests market bottoming / floor / oversold / buy) |
| `p_peak` | float | P(text suggests market peaking / overheated / due correction) |
| `p_turn` | float | P(text describes a change of direction / turning point) |
| `p_forward` | float | P(text has a forward-looking view) |
| `scored_at` | str | UTC timestamp of the scoring call |

Question definitions (one systemone call per unit, 6 questions):
- `tone`: choice of bullish/neutral/bearish about the **freight/earnings
  outlook** of the unit's segment. Market reporting of falling rates counts as
  bearish; a forward view takes precedence over the current quote.
- `score`: the 5-level list above, same semantics as tone.
- `bottom` / `peak` / `turn` / `forward`: yes/no (noul) questions.

For Clef the `noul` answers have no `probabilities` — only `noul` (the P(yes));
we use that directly. For d3/d3-flash the probabilities are identical to the
`noul` value.

### weekly.parquet (one row per segment × ISO week)
| column | type | meaning |
|---|---|---|
| `iso_year`, `iso_week` | int | ISO week of the units' issue_date |
| `week_end` | str | Friday date of that ISO week (YYYY-MM-DD) |
| `segment` | str | as above |
| `n` | int | number of units in the cell |
| `tone_mean` | float | mean of (p_bull − p_bear) over the cell (−1..1) |
| `dispersion` | float | std of (p_bull − p_bear) over the cell |
| `p_bottom_mean` | float | mean p_bottom |
| `p_peak_mean` | float | mean p_peak |
| `p_turn_mean` | float | mean p_turn |
| `p_forward_mean` | float | mean p_forward |

## Consumers

- **W1 (composites):** use `tone_mean` / `p_bull−p_bear` as a per-segment
  sentiment series. `dispersion` is the cross-broker disagreement signal.
- **W9 (Cycle Compass wording-shift detector, F.2a and alerts):** use
  `p_bottom_mean` / `p_peak_mean` / `p_turn_mean` as cycle-position indicators
  and their changes over weeks as the shift/alarm signal.

## Reproduce

```
python -m scripts.sentiment.decide_gold --n 300     # gold sets (bench only)
python -m scripts.sentiment.decide_bench             # model benchmark
python -m scripts.sentiment.decide_bulk --model d3   # all units (resumable)
python -m scripts.sentiment.decide_weekly            # weekly aggregation
```

The client (`kb/amd_decide.py`) reads keys from `~/.dsh/.credentials.yaml`
(`AMD_TOKENLAB_API_KEY_1..8`) at runtime, rotates them with a 6/min/key token
bucket, respects the budget header floor (0.5 USD), and caches every successful
call in `kb/state/_decide_cache/decide_cache.sqlite3`, so reruns are free.
