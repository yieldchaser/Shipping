# Broker Voice Sentiment (W1)

Turns weekly broker commentary into per-segment sentiment: ranked by segment,
combined into mega composites, backfilled to 2019, with a "who called it right"
track record.

## Pipeline

```
units.py  ->  score.py  ->  validate.py  ->  aggregate.py  ->  track_record.py  ->  export.py
  stage 1       stage 2        stage 3           stage 5             stage 6            stage 7
```

Plus `run_weekly.py` (stage 8) for incremental automation.

### Stage 1 — units (`units.py`)
Builds `data/sentiment/units.parquet.gz` (~22.8k units):
- **Fearnleys API** comments (`data/derived/fearnleys_broker_comments.csv`),
  segment from `comment_type`, deduped on `(segment, norm_ws(text))`.
- **Rule-based splitting** of other brokers' extracted MDs by markdown heading /
  bold labels / vessel-in-text. Sources: Baltic, Banchero, Intermodal, Gibson,
  Affinity, Star Asia, Advanced Shipping, Xclusiv, Clarksons, Breakwave, Drewry,
  Poten, Signal, Fearnleys PDF, plus Best Oasis / GMS / Athenian demolition.

```bash
python -m scripts.sentiment.units --all
python -m scripts.sentiment.units --source gibson
```

### Stage 2 — scoring (`score.py`)
Labels each unit with DeepSeek-V4-Flash (AMD Token Lab, OpenAI-compatible):

| field        | type            | meaning                                        |
|--------------|-----------------|------------------------------------------------|
| `tone_now`   | -2..+2          | current market tone vs last week               |
| `outlook`    | -2..+2 or null  | forward call (null if none)                    |
| `horizon`    | days/weeks/months|null; null when outlook null                     |
| `confidence` | 0..1            | desk certainty                                 |
| `drivers[]`  | short nouns     | tonnage, cargo, weather, geopolitics, ...      |
| `quote`      | verbatim        | substring of unit text backing tone_now        |

Batches of 8 per call; `quote` must be a verbatim substring (validated, else
blanked). Cache by `text_hash` in `data/sentiment/scores.jsonl.gz` — runs
resume and never re-score finished units. Thread-parallel (6 workers).

```bash
python -m scripts.sentiment.score            # full backfill (resumable)
python -m scripts.sentiment.score --limit 16 # quick test
```

### Stage 3 — validation (`validate.py`)
Three independent checks, gate = sign agreement ≥ 0.80:
1. **Fearnleys trend gold** — 6,994 native route labels (Firm/Firmer/... →
   ±1/0) vs `tone_now` on overlapping (date, segment).
2. **Breakwave stance** — Momentum/Sentiment Positive/Neutral/Negative flags.
3. **Judge re-score** — Gemma-4-31B-IT blind re-label of a stratified sample;
   sign agreement + Cohen's kappa.

```bash
python -m scripts.sentiment.validate
```

### Stage 5 — aggregation (`aggregate.py`)
Weekly (ISO year-week) composites per segment = mean tone_now across brokers.
Mega composites:
- **Dry Bulk** = 0.4·Capesize + 0.3·Panamax + 0.3·Supramax (Handysize separate)
- **Tanker** = equal VLCC / Suezmax / Aframax / MR-LR1
- **Gas** = equal LNG / LPG
- **All-Shipping** = mean of Dry Bulk / Tanker / Gas

```bash
python -m scripts.sentiment.aggregate
```

### Stage 6 — track record (`track_record.py`)
Only `outlook` is ever scored as a prediction. Compares outlook sign against the
realised log change of the matched rate series over t+1 / t+4 / t+8 weeks.
Rate series: Baltic index points (dry), fearnpulse route TCE (VLCC/Suezmax/
Aframax/LNG/LPG), BCTI (MR/LR1), Drewry WCI (containers). Brokers ranked with
≥ 52 scored calls.

```bash
python -m scripts.sentiment.track_record
```

### Stage 7 — export (`export.py`)
Writes `data/kb_site/sentiment.json` (< 1.5 MB, deterministic):
`latest_mega`, `mega`, `segments`, `latest_segments`, `heatmap`, `track_record`,
`divergence`, `drivers`, `meta`.

### Stage 8 — weekly run (`run_weekly.py`)
Incremental: scores only new units (cache-skipping), then re-aggregates,
re-evaluates track record and re-exports. Safe to run on a schedule.

```bash
python -m scripts.sentiment.run_weekly
```

## Data
- Units: `data/sentiment/units.parquet.gz` (+ `units.jsonl.gz`)
- Scores: `data/sentiment/scores.parquet.gz` (+ `scores.jsonl.gz` cache)
- Validation: `data/sentiment/validation.json`
- Aggregates: `data/sentiment/aggregated.parquet.gz`,
  `data/sentiment/aggregated_mega.parquet.gz`
- Track record: `data/sentiment/track_record.parquet.gz` (+ `.json`)
- Site export: `data/kb_site/sentiment.json`

## Keys / cost
- Two keys: `AMD_TOKENLAB_API_KEY_2` / `_3` (read at runtime from
  `~/.dsh/.credentials.yaml`, `refs.*`). Never printed or committed.
- ~1 LLM call per 8 units; ~2.9k calls for the full backfill.
- Budget guard: stop if `x-ratelimit-remaining-user-budget-usd` < 0.50.

## Tests
```bash
python -m pytest tests/test_sentiment_units.py -q
```
Do NOT run full `pytest` in this repo — the conftest reverts data dirs.
