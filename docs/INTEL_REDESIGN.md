# Intelligence tab (Research tab redesign)

The old Research and Broker Desk tabs are merged into one **Intelligence** tab with six views.
Everything is static: the site loads JSON from `data/kb_site/`, built by `python -m scripts.intel.build`.

## Views

| View | Question it answers | Data file |
|---|---|---|
| Today's Call | What is the read on each segment this week, buy or avoid? | `today_call.json`, `ask_playbook.json` |
| Broker Pulse | What are broker desks saying, and how has each desk's tone moved week by week? | `broker_pulse.json`, `pulse_waves/` |
| Cycle & Turning Points | Where is each segment in its cycle, and what happened after similar past states? | `cycle_score.json` |
| Track Record | Did the calls and the rules work, out of sample? | `track_record.json`, `rulebook.json` |
| Ask the Desk | "Is it a good time to buy dry bulk?" answered with a decision card | `ask_playbook.json`, `search/` |
| Library & Regimes | What do the reference books and filings say about each regime? | `library_digest.json`, `library_pub/` |

Front-end modules live in `assets/intel/` under `window.Intel`. Bump the `?v=N` cache key in
`index.html` whenever a module changes.

## Pipeline

1. `scripts.sentiment.units` splits broker reports into dated, per-segment statements.
2. `scripts.sentiment.score_v2` scores each statement (direction, strength) with an LLM
   (AMD Token Lab, `DeepSeek-V4.1-Flash`). Results are cached by text hash in
   `data/sentiment/scores_v2.jsonl.gz`; `--parquet-only` rewrites the parquet the build reads.
3. `scripts.intel.rulebook_extract` (local only, needs the private KB) paraphrases timing rules
   from the reference books onto a fixed indicator vocabulary. No book text is stored; a guard
   drops any rule that copies 8 or more consecutive words.
4. `scripts.sentiment.score_local` scores whatever the LLM has not reached with a keyless model
   (TF-IDF ridge + multinomial logistic blend) retrained on every LLM label each run, so the daily
   build keeps working when an API key expires. LLM scores always replace local ones.
5. `scripts.intel.build` computes pulse, cycle, track record, rulebook, the point-in-time replay of
   the call (`replay.py`), the decision cards and the library digest, then writes a manifest with
   SHA-256 per file.

`.github/workflows/intel_daily.yml` reruns steps 1, 2 (if an AMD key secret works), 4 and 5 daily.

## Method

- **Cycle percentiles are trailing** (expanding window), so every backtest only uses what was
  known at the time.
- **Forward returns** are measured at 13, 26 and 52 weeks. The last 52 weeks are excluded from tests.
  Weeks are grouped into **episodes** (a new episode starts after a 13-week gap) so one long spell
  counts once, not fifty times.
- **Rule verdicts** (per segment): *Supported* needs at least 3 episodes and 20 weeks, a median
  26-week excess return of at least +5 points in the rule's direction and a hit rate of at least
  55%. *Contradicted* is the mirror image. Everything else is *Inconclusive*.
- **Book rules** are clustered by (indicator, condition, direction). Statements describing what
  the crowd typically does ("herd") are tested with the opposite sign, because the books present
  them as the mistake.
- **Desk rules** are four rules written from the data and the owner's own buying record:
  `dip_buy` (rate 30% or more below its 26-week high while the 5-year level is 60 or below),
  `falling_knife` (same drop from a stretched level), `q1_seasonal` (dry bulk, Jan to Mar, rate below
  its 52-week median) and `deep_discount` (rate below 0.75 times its 52-week median). The dip rule
  also carries a 3 by 3 robustness grid (drop 20/30/40%, level cap 50/60/70).
- **Decision card** edge is a weighted blend of five evidence lines, each capped at plus or minus 30:
  nearest historical states (kNN, 0.40), zone and momentum (0.25), all weeks in the zone (0.10),
  tested rules switched on now (0.15) and broker sentiment extremes (0.10).
- **Call ladder.** BUY needs edge of +10 or more and a rise rate of 60% or more; SELL / AVOID needs
  edge of -10 or less and a rise rate of 45% or less. Otherwise an edge beyond plus or minus 4 is a lean,
  and anything smaller is NO EDGE: WAIT. A peak-risk flag downgrades a buy one step, and Low
  confidence (evidence lines disagree) caps the call at a lean.

- **Replay.** `replay.py` rebuilds the card for every week since 2001 from data known that week
  (neighbours and rule records only from weeks whose 6-month outcome was already known) and
  scores the calls against what followed. Each live card carries its call type's replayed record;
  a weak record (right under 55% of weeks, or a wrong-sign excess) forces Low confidence and a lean.
  Big turns (moves of +60% or -40% between pivots) are audited: caught, late, missed or wrong way.

## Limits

- Per-desk sentiment history only goes back as far as each desk's archive.
- Crude tanker benchmarks start in May 2018, so the tanker model has far less history than dry bulk.
- See `docs/INTEL_AUDIT_LOG.md` for every open finding.
- Book rules cover only indicators the site can measure; many book rules are untestable and
  are shown as such.
- Nothing here is investment advice; the cards report what history did after similar states.
