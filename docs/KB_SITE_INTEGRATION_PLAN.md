# KB → Website Integration Plan ("Research" tab)

Written 2026-12-04 after the kb-build close-out (`kb-snapshot-2026-12-03`, kb-build HEAD `91914d8dd3`).
Owner: Prateek. Designer/reviewer: Claude. Heavy coding: DeepSeek Harness agent on branch `kb-site`.

## 0. Facts this plan stands on (all checked 2026-12-04)

| Fact | Evidence |
|---|---|
| KB is frozen at **2026-11-07**. Nothing published since is in it. | `max(claim.published_at)` = 2026-11-07 |
| The weekly KB updater has **never run**: it lives only on `kb-build`. | `gh run list --workflow kb_update.yml` → 404 on default branch |
| Raw ingest on `main` is alive: broker reports, Fearnleys, Gibson, Seabreeze landed 12-02/12-03. | `git log origin/main` |
| `Process Knowledge Base` workflow fails intermittently (2 of last 8) on a rebase conflict with AIS/fleet files, not on content. | run 2026-12-04 05:36, "unmerged files" on `data/geospatial/*` |
| Claims carry direction (up/down/flat/mixed) and publisher: 79,411 claims, 26 publishers active Sep–Nov. | `claim` x `document` |
| **Vessel segments are almost never claim subjects.** Capesize/Panamax/Supramax don't appear in the top-25 subjects. Iron ore, crude and China do. | subject_id histogram Sep–Nov |
| Analyst mode is strong; free-form Q&A is weak. | rubric 30/30, backtest hit 1.0 (n=20); eval: numeric exact 0.44, recall@20 0.48, multihop F1 0.10, faithfulness 0.52 |
| `period_summary` table is empty in `kb.duckdb`. P6 time-tree lives in its own node files. | table count 0 |
| Site = one static `index.html` (3.5 MB) on GitHub Pages. It has an Intelligence tab (alerts, health score, brief, Q&A copilot with user-supplied Groq/OpenRouter key). | `index.html` |

Honest status: we have built a very good **structured** brain (series, transactions, forecasts with outcomes, broker views with quotes, discovered links) and a **mediocre free-text answerer**. The plan exposes the strong parts first and fixes the weak part before calling it a "superpower".

## 1. Where it goes on the site

New top-level tab **Research** (next to Intelligence). Name chosen to be plain and to describe what it is: research from brokers and analysts, not live signals.

| Tab | Keeps | Gets / loses |
|---|---|---|
| Intelligence | alerts, Market Health Score, daily brief | **loses** the free-text Q&A copilot (moves to Research) |
| Research (new) | — | Broker Sentiment board, Segment Outlook, Forecast Scorecard, Desk Questions, Ask the KB, Hidden Links |
| ETFs | ETF copilot stays (ETF-specific, its own grounding) | — |

Sections of Research, top to bottom:

1. **Broker Sentiment board.** Rows: Capesize, Panamax/Kamsarmax, Supramax/Ultramax, Handysize, VLCC, Suezmax, Aframax/LR2, MR/LR1 (clean), LNG, LPG, Containers. Columns: net score (−100..+100) for the last 2 weeks, change vs. the prior 2 weeks, number of brokers, bull/bear split, and a sparkline over 26 weeks. Click a row to see each broker's latest one-line view, its quote and a link to the source document. A ranking toggle sorts by score or by change in score.
2. **Segment Outlook.** For each segment: the brokers' forward views and forecasts (horizon, direction, printed number), plus the consensus and the spread between brokers.
3. **Forecast Scorecard: who called it right.** Past forecasts with a numeric target are compared with the realised series value. Hit rate per publisher, per segment.
4. **Desk Questions.** About 40 curated questions answered weekly by `kb.ask` analyst mode with citations. Examples: "Where are Capesize rates vs. the 5y range and what do brokers expect next quarter?", "Is it a good time to buy a 10-year-old Supramax?", "What is driving VLCC rates?", "Which routes are the most overheated?". Each answer shows confidence, the date it was built and its citations. It carries a fixed "not investment advice" line.
5. **Ask the KB.** A free-text box (see §3).
6. **Hidden Links.** The top P7 discoveries (FDR-controlled, out-of-sample checked) in plain English.

## 1b. Broker Voice Sentiment: full design (owner idea, 12-04)

### Sources, by how cleanly they map to a segment

| Tier | Source | Segment label | History | Volume |
|---|---|---|---|---|
| A (labelled) | **Fearnleys API** per-segment weekly comments: Capesize, Panamax, Supramax, VLCC, Suezmax, Aframax, LNG, Gas East/West, SnP, Chartering | given by the API (`comment_type`) | dry 2019-02 → 2026-12-02; tank ~2018 → | about 10 per week |
| A (structured) | **Fearnleys tanker route trend words** (WAFR/UKC, WAFR/USG, CROSS MED, BITR-1..3, BOT/WEST, MEG/EAST): Steady, Slow, Stable, Soft, Softer, Firmer, Firm, Active | route → segment map | ~1,100 weeks per route | 8 per week, **no LLM needed**: fixed word → score table |
| B (section-labelled) | KB sections whose heading names a segment: Banchero, Baltic, Signal, AST, Drewry, Breakwave, SSY, Gibson | heading path | KB 2004 → | ~1,300 sections since June |
| C (mention-labelled) | Star Asia, Best Oasis, Intermodal, Xclusiv, Affinity, GMS, Hellenic, Clarksons Hellas, Lion, Poten, Seabrokers… | segment found in the chunk text (alias list) | KB 2004 → | largest |

### Scoring each comment

One LLM pass per (comment or chunk) × segment. Output JSON per segment mentioned:
- `market_now`: −2..+2 (how the market is moving now: "rebound", "firmer", "softened").
- `outlook`: −2..+2 or null (the forward view: "expected to firm into Q1").
- `drivers[]`: short tags (iron ore, Brazil, China steel, congestion, Red Sea, OPEC+, tonnage supply…).
- `quote_sids`: verbatim sentence ids (must quote; no quote → row dropped).
- `region` (Atlantic/Pacific/both) where stated.

- **Model:** V4.1-Flash-1017 (AMD/Ultrafast, $0).
- **Gold gate:** 200 hand-checked rows (40 per tier A, B and C plus 80 mixed), with agreement on sign ≥ 0.90 and κ ≥ 0.7. The judge is Gemma on a 5% sample every week.
- Tier-A trend words use a fixed table (Firm/Firmer +1/+2, Steady/Stable/Active 0, Slow/Soft/Softer −1/−1/−2). That table is versioned; no model call.

### Aggregation: both views the owner asked for

1. **Per broker × segment × week.** Mean of `market_now` and of `outlook`, plus the count of comments.
2. **Segment composite** (Capesize, Panamax/Kamsarmax, Supramax/Ultramax, Handysize, VLCC, Suezmax, Aframax/LR2, MR/LR1, LNG, LPG, Containers):
   - weight each broker by its *track record* for that segment (see 4; equal weight until ≥ 26 scored weeks);
   - decay weights with a half-life of 2 weeks;
   - show the number of brokers, the bull/bear split and the dispersion (how much brokers disagree).
3. **Mega composites:**
   - **Dry Bulk** = Cape 40 / Panamax 30 / Supramax 30 (the BDI's own weights), with the Handysize composite shown alongside.
   - **Tanker** = VLCC/Suezmax/Aframax/products, weighted by fleet DWT share from our fleet data.
   - **Gas** = LNG and LPG.
   - **All Shipping** = DWT-weighted across the three.
4. **Track record ("who called it right").** For every broker × segment, the correlation and sign-hit rate of `outlook` at week t vs. the realised change in that segment's TCE/route index over t+4 and t+12 weeks. Fearnleys has 7 years of history, so this can be measured, not assumed. The same test on the composite answers "does broker sentiment lead rates?". Report it honestly, even if the answer is "only weakly".

### What the board shows

- **Ranking table:** segments sorted by composite now, or by 4-week change. Each row has a sparkline of 52 weeks of composite against the segment's rate index.
- **Mega gauges:** Dry Bulk, Tanker, Gas and All Shipping, each with a dial and a 4-week arrow, plus a history chart of the composite vs. BDI/BDTI since 2019.
- **Broker × segment heatmap:** each cell is the latest score; hover shows the one-line view and the quote; click opens the source.
- **Divergence flags:** sentiment ↑ while rates ↓ for 3+ weeks, or the reverse; brokers splitting (dispersion in the top decile); a broker flipping sign.
- **Drivers cloud per segment:** the most cited drivers this month vs. last month.
- **Backfill:** Tier A for full history (cheap, ~10 a week × 360 weeks); Tier B/C back to 2024-01. After that it updates weekly from the same pass.

## 2. Data flow

```
main: raw PDFs/MDs ──(existing ingest)──► data/, corpus/
          │
          ▼  weekly kb_update.yml (moves to main)
kb/state/kb.duckdb  (local + release asset)
          │
          ▼  kb/site_export.py   (new, deterministic, no LLM except sentiment tagging + desk answers)
data/kb_site/*.json   (< 5 MB total, committed, served by Pages)
          │
          ▼
index.html Research tab (fetch JSON, render)
```

New pieces:

- **Segment tagging pass** (`kb/p9_segment_sentiment.py`). The KB doesn't tag claims by segment, so this pass reads every broker market-commentary chunk from the last 26 weeks, rolling forward weekly. For each chunk and each segment mentioned it outputs `{segment, direction (bull/bear/neutral), strength 1-3, horizon (now/1-3m/3m+), quote (verbatim sentence ids)}`.
  - Model: DeepSeek-V4.1-Flash-1017 via AMD Token Lab or Ultrafast, at $0.
  - Judge: Gemma on a 5% sample.
  - Gate: precision ≥ 0.90 on a 150-row hand-checked gold set, built the same way as P4b. The quote must be verbatim.
- **`kb/site_export.py`** writes the following files and must fail closed: a missing file means the section shows "not built", never a fallback number.
  - `sentiment.json`
  - `outlook.json`
  - `scorecard.json`
  - `desk.json`
  - `links.json`
  - `meta.json` (built_at, kb_through date, counts)
- **Weekly job.** Extend `kb_update.yml` as follows:
  1. update the KB;
  2. run the segment pass on new chunks;
  3. run `site_export`;
  4. re-answer the Desk Questions;
  5. commit `data/kb_site/` to main.

  Cost gate: ≤ $1/week; the free tiers cover it.

## 3. How "Ask the KB" should work (recommended change)

Today: the browser sends the question plus some wiki/cache text to Groq/OpenRouter with the user's key. That cannot reach the KB, which is 3 GB and doesn't fit in a browser.

Recommended: a **small hosted KB API**.

- **Host:** a free Hugging Face Space, CPU, 16 GB RAM. It downloads the public, book-free release snapshot and runs `kb.ask`.
- **Endpoint:** `POST /ask {question}` → `{answer, confidence, citations[], status ok|not_in_data}`.
- **LLM:** the composer key is a Space secret (AMD/Enclave/NIM), never the browser's. Rate limit is 20/h per IP.
- **Browser fallback:** the site calls the Space. If it's down, the box says so and offers the Desk Questions. It does not silently fall back to the ungrounded copilot.
- **Why not keep the browser-key design:** retrieval must happen next to the data. Sending a 3 GB KB's best chunks requires the KB to be where the search runs.

Before it is exposed as anything more than "beta", fix the weak eval numbers. That is the architecture change that P8 deviation 2 points to:

1. Add a **graph arm** to `kb.ask`: entity resolution → 1–2 hop expansion over `edge`, `event_role`, `discovered_link` and `record_txn` → candidate chunks, fused with FTS and vector search by reciprocal-rank fusion (RRF).
2. Lift the `T.search` k=50 clamp to 200 and add a reranker.
3. Re-run the P7 eval. Target: recall@20 ≥ 0.75 and faithfulness ≥ 0.85 before the "beta" label comes off.

## 4. End-to-end ingest verification (owner question: "is the whole workflow working?")

Answer today: **raw → stored works; stored → KB does not run (KB frozen 11-07); tables → joined series is unverified since 11-07.**

Verification job `scripts/audit/e2e_freshness.py` checks each publisher (Drewry, Signal, Star Asia, Seabrokers, Banchero, Fearnleys, Gibson, Breakwave, Intermodal, Xclusiv, Hellenic, …) at every stage:

| stage | check |
|---|---|
| fetched | newest raw file date vs. the publisher's cadence (`docs/CORPUS_CADENCE_AND_AUDIT.md`) |
| parsed | MD exists for every raw file; no empty or garbage MDs (length, table count vs. the previous issue) |
| tables | each recurring table of the publisher is present in the newest issue, with the same header shape as the previous issue |
| series | each recurring series has `last_period` ≥ newest issue period; values are not flatlined |
| KB | the newest issue's doc_id is in `document`; its claims and observations are present |
| site | the cards and charts that read the series show the new value |

Output: `data/audit/e2e_freshness.json` plus a red/green panel in the Research tab footer ("Pipeline health"). Fixes are a separate lane per red row.

Also fix the `Process Knowledge Base` rebase race: pull with `-X theirs` scoped to `data/geospatial/**` and `data/views/signal/**`, or retry the commit 3 times, like `mirror_commit_to_main`.

## 5. Order of work

| # | Work | Who | Cost |
|---|---|---|---|
| 1 | Merge `kb-build` → `main` (kb/, workflows; no state). Updater runs weekly. | Claude reviews, DSH does it | $0 |
| 2 | Catch-up `kb update` for 11-07 → today | DSH | AMD points |
| 3 | E2E freshness audit + PKB race fix | DSH, Claude reviews | $0 |
| 4 | Segment sentiment pass + gold gate | DSH | AMD points |
| 5 | `site_export` + Research tab UI (sentiment, outlook, scorecard, links, desk) | DSH codes, Claude reviews UI | ≤ $2 |
| 6 | Graph arm + k lift + eval rerun | DSH | ≤ $5 |
| 7 | HF Space KB API + "Ask the KB" box | DSH, after owner OK to publish | $0 |

AMD points (~24.5) expire 12-13/14. They are extendable once by +15 days, from 12-08. Request the extension on 12-08.

## 6. What it is and isn't

Is: a sourced view of what every broker says about every segment, how it changed, who has been right, and where rates sit against history. It answers "good time to buy a Capesize?" with the evidence both ways and the brokers' track records.

Isn't: a trading signal, or financial advice. Every answer carries citations and a confidence; anything not in the data returns `not_in_data` (refusal accuracy 1.0).
