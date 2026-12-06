# Intelligence tab: audit log

Running list of what was found in the Intelligence tab and its data pipeline, what was
done about it, and what is still open. Newest session first. Status: FIXED, OPEN, WONTFIX.

## 2026-12-06 (second pass)

### Data coverage

| # | Finding | Status |
|---|---|---|
| D1 | Poten: 1,095 weekly essays on disk, 81 statements scored (7%). The heading splitter needs a segment name in a heading; Poten writes one essay under a thematic title, so almost everything was dropped. Poten was also restricted to MR/LR1 only. | FIXED: prose splitter (paragraph -> vessel class named in it, else the essay's dominant class); Poten covers VLCC, Suezmax, Aframax, MR/LR1, LNG, LPG and joins the clean-tanker basket. |
| D2 | Sources never read for sentiment: SSY (535 files), Fearnleys monthly outlooks (192), Lion (56). | FIXED: SSY (Capesize commentary), Fearnleys Research (tier 2, dry/tanker/gas baskets), Lion (demolition only). |
| D3 | Sources partly read: Breakwave 15%, Signal 44%, Baltic 56%, Star Asia 63%. Dailies, essays and new layouts produced no units. | FIXED: prose splitter as a second pass on files the source's own splitter misses, without guessing a segment from the rest of the report. |
| D4 | Statements went from 22,826 to 36,904. New ones are scored by the LLM in priority order (Poten, Fearnleys Research, SSY, Signal first); the keyless local model covers any not reached yet. | FIXED |
| D5 | Clarksons S&P bulletins (188), Carriers (141), Agora (220): mostly deal lists and numeric tables. Clarksons prose is about newbuild orders and would be mislabelled as freight tone. | OPEN: needs an S&P-specific scorer (asset-price tone), not the freight rubric. |
| D6 | ISM (coasters, mini-bulkers) and Seabrokers (offshore) are outside the tracked segments. | WONTFIX for sentiment; they stay in the Library. |
| D7 | Drewry AIS utilisation notes are bullet lists of numbers, not commentary. | OPEN: read them as a utilisation series instead of as sentiment. |
| D8 | Crude tanker benchmarks (VLCC, Suezmax, Aframax) start in May 2018 in the Fearnleys feed, which is already pulled back to 1970. The tanker cycle model therefore has 8 years of history against 27 for dry bulk. | OPEN: build a 2004+ tanker rate series from the rate tables in Poten and Gibson reports. |
| D9 | Fearnleys API comments: separate PDF channel overlaps (dedup by desk, segment, week and text). | OK |
| D10 | Positioning pillar (port congestion) read 1st percentile in every segment. Two artefacts: the week still in progress was summed as a full week (PortWatch daily data ends 27 Nov, so the week to 29 Nov had 5 of 7 days), and the fleet sync appends live gas arrival snapshots (a different measure: 0-1 ships now vs ~7 calls a week) to the weekly LNG/LPG series, which read as a collapse at every terminal. | FIXED: the matrix drops an incomplete last week; the pillar uses only complete Sunday weeks up to the last day of daily data, carried forward up to 2 weeks for the publication lag. Dry bulk now reads 33rd pct, LNG 22nd, tankers 2nd. |
| D11 | `compute_gas_metrics.py` z-scores a live arrival snapshot against weekly call baselines, so the Cargo & Flows gas hubs show false COLLAPSE flags too. | OPEN: compare like with like (rolling 7-day calls) or label the snapshot separately; that script runs in the local fleet sync. |

### Automation

| # | Finding | Status |
|---|---|---|
| A1 | Daily scoring depended on one AMD key that expires on 5 Jan 2027. | FIXED: AMD_TOKENLAB_API_KEY_1 and _11 set as repo secrets; an LLM failure no longer fails the job; `scripts/sentiment/score_local.py` scores anything the LLM has not reached (TF-IDF ridge + multinomial logistic blend, retrained on every LLM label each run; out of sample 2024-26: r = 0.81 per statement, 0.85 per segment-week, direction right 87%). |
| A2 | Book-rule paraphrases were only checked against their own passage; 8 shared 10-word runs with other books. | FIXED: library-wide 8-word scrub after extraction (`rulebook_extract --scrub-only`). |
| A3 | score_v2 "per minute" rate looked 5x too high. It was units per minute (6 units a batch), not batches. | FIXED: labelled "units/min" with an ETA. |
| A4 | A watcher that polled for running processes fired early on 12-06. | Lesson: wait on the PID, not on a process-name search. |

### Did the call work? (point-in-time replay, `scripts/intel/replay.py`)

| # | Finding | Status |
|---|---|---|
| R1 | Replaying the card week by week since 2001 with only the data known then: BUY weeks were followed by higher rates 74% of the time (+37 pts vs an average week); SELL weeks only 51% (-6 pts). Buy signals work, sell signals are a coin flip. | FIXED in product: every card carries its own replayed record; a call whose record is weak (right < 55% or wrong-sign excess) is shown with Low confidence and kept to a lean. |
| R2 | Dry bulk (Capesize, Panamax, Supramax, sector): the state-based evidence has no skill at 6 months (rank correlation about 0); BUY calls lost money. Handysize is the exception. | DISCLOSED on the cards and in Track Record. Tested and rejected: walk-forward adaptive weights (worse everywhere), a "don't fight the tape" momentum guard (no gain). OPEN: dry bulk needs different evidence (FFA curve, port congestion, iron ore and coal flows) rather than re-weighting. |
| R3 | 2026 tanker rally: the card caught the start (BUY Jun-Jul 2025, rule "buy the dip"), then turned to AVOID once rates read "overheated" and stayed there while VLCC rates rose another 150-500%. Mean-reverting evidence fights a supercycle breakout. Broker outlook was at the top of its range in late 2025 and early 2026. | DISCLOSED in the replay. Tested 12-06 with every statement LLM-scored (Poten, Fearnleys Research included), point in time: muting AVOID when the 8-week broker outlook is in its top quarter (or top 10%) left SELL accuracy at 50-52%; turning those weeks into LEAN BUY made LEAN BUY worse (54% -> 53% right, excess -4 -> -5 pts). It would have flipped 12 VLCC weeks in 2025-26 to LEAN BUY but costs more elsewhere. REJECTED: broker outlook has no 6-month forward value on its own. The momentum guard was rejected earlier too; the 2026 leg was driven by shocks (sanctions, Hormuz in Feb 2026) that none of the state-based evidence carries. OPEN: shock and event inputs. |
| R4 | The first turn audit counted a turn as caught if any right-way call appeared in the 12 weeks before; calls flip often, so that was too generous. | FIXED: caught only when most of the 8 weeks before the turn pointed the right way; "wrong way" is reported separately. |

### UI and charts

| # | Finding | Status |
|---|---|---|
| U1 | Broker Pulse: consensus and outlook lines were drawn straight across months with no commentary (spanGaps: true). | FIXED: lines bridge at most 2 missing weeks; longer gaps stay blank. |
| U2 | The dashed outlook line and the normal-range band could not be switched off. | FIXED: "Outlook line" and "Normal range" toggles. |
| U3 | One desk, week by week: the 8-week average was joined across years with no notes (flat amber line); the picker offered desks with almost no coverage first. | FIXED: no joining across gaps; desks sorted by weeks with notes in the last year (shown in the picker); stale and patchy coverage called out under the chart. |
| U4 | Container appears as a segment with no scored commentary. | FIXED: dimmed with a tooltip. |
| U5 | Cycle Score history chart joined gaps of any length. | FIXED: 2 weeks max. |
| U6 | Ask card headline said rates rose "25% of the time" next to a tile saying "42%". Both right (closest cases vs all evidence) but unlabelled. | FIXED: both labelled. |
| U7 | Pulse footnote: "calibrated against a hand-labelled set (MAE <= 0.5)". True (71 statements, MAE 0.47, 99% within 1 point); now stated with the numbers and the local-model share. | FIXED |
| U8 | Library regime quotes and Cycle analogue quotes were often lowercase fragments or bare rate prints ("The market closed at WS 152.5 for ..."). | FIXED: prefer quotes of 8+ words with under 8% digits (85% of quotes qualify), first letter capitalised. |
| U9 | Publisher directory did not show which publishers feed broker tone, so coverage gaps like Poten's were invisible. | FIXED: "In Pulse" column (statements scored per publisher; Fearnleys channels pooled). |
| U10 | Track Record caveat ("buy signals have worked...") was hand-written and would go stale. | FIXED: written from the replay scorecard on every load (which segments BUY / SELL have worked in, which have no edge). |
| U11 | Ask the Desk contradicted itself: Cycle Timing said "VLCC is firm: hold exposure, add only on dips" while the VLCC Buy-or-Sell card said LEAN AVOID, do not add (same for MR/LR, VLGC, Panamax, Supramax). | FIXED: timing cards lead with the buy-or-sell call and their verdict is rewritten where the zone wording and the call disagree. |
| U12 | "Edge vs an average week −19.7 pts" did not say what the points measure; "Rose afterwards, all evidence" wrapped and read oddly. | FIXED: "Move vs normal, 6m" (benchmark move after past cases like today minus the move after an average week, with tooltip) and "Chance of higher rates, 6m"; Today and Cycle views use the same wording. |
| U13 | Panamax closest match "moved 0.0% over 12 weeks" (Dec 2005) looked like a bug. | OK: pre-2008 Panamax is a round-number broker T/C assessment, flat at $17,000 over those 12 weeks. |
| U14 | Broker Pulse chart fixed at -5 to +5 while tone lives within about ±3, so lines were squashed into the middle third. Signal history said "benchmark fell −2.1%". | FIXED: y range fitted to what is drawn (±2 to ±5, whole points); "fell 2.1%". Same for the one-desk chart. |
| U15 | Sector tone labels wrapped ("54 / stmts"). | FIXED: wider label column, count kept on one line. |
| U16 | Cycle Score history: the amber broker-tone percentile swings 0-100 and drowned the score line; no way to hide it. "Divergence −24.4" unexplained. | FIXED: tone line at 55% opacity with a "Broker tone line" toggle; label "Tone minus data". |
| U17 | Replay turn table: "+972% to Oct 2026" for the tanker sector looked wrong. | OK: the move is measured on the benchmark relative to its 5-year median (raw VLCC rates rose more than 20x over the same span); now stated in the column tooltip. |
| U18 | "Your buying dates" printed the date twice ("8 Feb 2019 Feb 2019 low"). | FIXED: "8 Feb 2019 low", "24 Apr 2020 COVID low". |

## 2026-12-06 (first pass)

Intelligence tab shipped (PR 66): merged views, decision cards, rulebook, per-desk chart, daily workflow. See INTEL_REDESIGN.md.
