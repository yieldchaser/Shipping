# AMD Decision-Model Benchmark (W12-B)

Date: 2026-12-04. Benchmark of AMD Token Lab decision models (`/v1/systemone`) and
chat models (`/v1/chat/completions`) on the two gold sets built for W12.

## Gold sets

| gold | n | construction | label distribution |
|---|---|---|---|
| `trend` | 300 | Fearnleys broker-comment trend words (routes CROSS MED/WAFR/USG/WAFR/UKC/BITR/BOT/WEST/MEG/EAST, 2019-04-11..2023-04-25), stratified 100/100/100 | bullish 100 / neutral 100 / bearish 100 |
| `ratedir` | 300 | dry-bulk units from `data/sentiment/units.parquet.gz`; label = sign of the segment's BULK TC rate change over the comment's ISO week | bullish 122 / neutral 85 / bearish 93 |

Majority baseline on `ratedir` = 122/300 = **0.407** (predict all-bullish). On
`trend` the majority baseline is 0.333 (balanced set).

W1 (chat-model tone labels in `scores.parquet.gz`) scores only 16 units — far too
thin for an agreement gold set. Reported as insufficient, not used.

## Results

### Accuracy / macro-F1 / calibration

| model | kind | trend acc | trend F1 | trend ECE | ratedir acc | ratedir F1 | ratedir ECE |
|---|---|---|---|---|---|---|---|
| **Gemma-4-31B-IT** | chat | **0.930** | **0.931** | — | **0.520** | **0.436** | — |
| **DeepSeek-V4-Flash** | chat | **0.840** | **0.843** | — | **0.520** | **0.471** | — |
| Clef | decision | 0.827 | 0.824 | 0.105 | 0.420 | 0.412 | 0.417 |
| d3 | decision | 0.803 | 0.808 | **0.068** | 0.440 | 0.429 | 0.442 |
| d3-flash | decision | 0.690 | 0.691 | 0.169 | 0.427 | 0.420 | 0.413 |
| Qwen3.8-27B | chat | — | — | — | — | — | — |

* Qwen3.8-27B: unavailable — HTTP 503 / timeout on every probe (keys 4,5,7,8). Not benchmarked.
* Failure rate = 0.000 for every model that ran (no unanswered units).
* `trend` gold n=300 for decision models, n=100 for chat models. `ratedir` same split.

### Latency (p50 / p95, seconds)

| model | trend | ratedir |
|---|---|---|
| d3 | 2.58 / 3.56 | ~same |
| d3-flash | 1.33 / 2.05 | ~same |
| Clef | 1.39 / 2.34 | ~same |
| DeepSeek-V4-Flash | 2.75 / 48.34 | 5.05 / 58.41 |
| Gemma-4-31B-IT | 5.08 / 26.67 | 5.30 / 21.22 |

Decision-model latencies measured fresh (8 live calls each, cache bypassed).
Decision models are 2–4× faster than chat and have a tight p95; chat p95 blows out
to 20–60s.

### Cost

Measured on the bulk run (`decide_bulk`, d3, 6 questions per unit in one call):
$0.41 budget delta per 490 API requests ≈ **$0.83 per 1,000 units** (6 questions each).
Full 22,160-unit corpus ≈ **$18** at d3. Budget floor is 0.5 USD on
`x-ratelimit-remaining-user-budget-usd`; the client stops when all keys are below it.

## Verdict

### (i) Bulk tone — use **d3**
d3 is the most calibrated decision model (ECE 0.068 on trend), near-Clef accuracy
(0.803 vs 0.827), and cheapest-fastest path to a full-corpus `unit_decisions.parquet`.
Clef wins accuracy on the synthetic word-task but is slower and returns **no
probabilities** on `noul` questions, so it cannot produce calibrated
`p_bull/p_bear` — d3 can. For the *trend-word* task the decision models all beat
chance but Gemma/DeepSeek chat models are 3–11 pts better; where accuracy is worth
chat-model latency, use Gemma.

### (ii) Bottom/peak detection (W9) — use **d3** with probabilities
`p_bottom`/`p_peak`/`p_turn` are `noul` questions. Clef answers noul without
probabilities (only the P(yes) in `noul`), so it is unusable for the
calibrated probability series W9's Cycle Compass needs. d3 gives probabilities
identical to the noul value and is well calibrated (ECE 0.068). Recommended.

### (iii) QA / judge — use **Gemma-4-31B-IT** (or DeepSeek as fallback)
Chat models decisively beat decision models on the tone task (0.930 / 0.840 vs
0.803 best decision). For spot-checking or judging whether a unit is bullish/
neutral/bearish, chat is the stronger judge. Cost is higher and latency p95 is
20–60s; batch with a thread pool.

## Honest failure: rate-direction is not predictable from a single comment

On `ratedir` (next-week rate direction from one comment), **every** model is near
or below the majority baseline:
d3 0.440, d3-flash 0.427, Clef 0.420, DeepSeek 0.520, Gemma 0.520 (baseline 0.407).

Decision models (0.42–0.44) are statistically at baseline; the two chat models
(0.52) clear it but remain weak. Calibration collapses on this task (ECE 0.41–0.44)
because the model is confidently wrong near noise. **Do not use any of these models
to predict next-week rate direction from a single comment.** If direction is
needed, it must come from the *rate series itself* (rate momentum), not from
comment text.

## Reproduce

```
python -m scripts.sentiment.decide_gold --n 300     # rebuild gold sets
python -m scripts.sentiment.decide_bench             # rerun benchmark (resumable)
# summaries land in data/sentiment/decision/bench/bench_summary.json
# per-model checkpoints: data/sentiment/decision/bench/<model>_<gold>.jsonl.gz
```

Full numeric detail (confusion matrices, per-model gold distribution) is in
`data/sentiment/decision/bench/bench_summary.json`.
