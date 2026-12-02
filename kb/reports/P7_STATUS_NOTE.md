# P7 instrument repair and slice status (2026-11-17)

Two slice-level defects, both measured on real P7 runs, neither a quality problem. Both fixed,
committed and pushed (`893ba90cdf`), tripwire clean, 196 tests green across the six P7 suites plus
the key-pool suite.

## Defect 41 -- no transient retry on the P7 paid-call funnel

`kb/ask.py._chat` is the ONE funnel every paid P7 call takes: the writer's planner and composer, the
`glm-5.3` escalation, the Gemma judge (`p7_analyst.judge_answer_cost`, `p7_eval.judge_faithful_cost`),
the backtest and the 30-question rubric set. It had **no** transient-retry ladder, while
`runner.Runner._one` (`kb/runner.py:422-445`) retries `429`/`5xx` with exponential backoff + jitter.

Measured consequences, both on real data:

* **Rubric slice, attempt 1** (`kb/state/p7/rubric.json`, built `2026-11-17T11:09:05`, wall
  1,248.9 s): `questions 30 graded 12 mean 0.8542 pass False`. `mean 0.8542` clears the frozen
  `analyst_mode_rubric 0.80`, but the frozen arm also requires `graded >= analyst_mode_questions (30)`
  and `ungraded_ok == 0`. `counts` was
  `{questions 30, ok 13, graded 12, failures 11, not_enough_data 0, not_in_data 2, malformed 4,
  error 11, ungraded_ok 1, judge_error 1, buckets_sum 30, balanced True}`; the 11 failure rows carry
  `HTTPError: HTTP Error 429` / `503`. **The fail-closed plumbing was correct** -- the gate caught it.
* **Backtest slice, attempt 1**: died outright on
  `urllib.error.HTTPError: HTTP Error 429: Too Many Requests`, traceback
  `p7_analyst.py:767 -> main:744 -> run_backtest:693 -> analyse:607 -> compose_analyst:404 ->
  ask.py:315 _chat -> llm_runner.py:218 urlopen` (`kb/state/tmp/bt2.log`), so no artefact was written
  and `p7_report --backtest` would have graded `present: False`.

A 429 is the provider asking us to come back, not a verdict about the corpus. Counting it as one
silently converts a rate limit into a failed gate. The outage is chronic and **external, not
self-inflicted contention**: the `p7_ask` ledger pass shows 13 `error` rows interleaved with
successes across `2026-11-17T10:39`-`11:07` (`10:53:29 ok glm-5.3`, `10:53:56 ok Gemma`,
`10:54:36 ok DeepSeek`, `10:55:08 ERR 429`, `10:57:36 ERR 503`, `11:04:49 ERR 429`,
`11:07:09 ERR 503`, `11:07:14 ERR 429`).

### Fix (never a threshold change)

`_chat` rides a bounded ladder: `RETRY_ATTEMPTS 4` (env override `KB_RETRY_ATTEMPTS`),
`base * 2**attempt` capped at `RETRY_MAX_S 30` s plus jitter -- the same shape as
`kb/runner.py:435`. Only transient states are admitted (`_is_transient`): HTTP `429`/`>=500`, and
`URLError`/`TimeoutError`/`ConnectionError`. A `400`/`401`/`404` or a decode fault fails on the first
try rather than burning budget and hiding the cause. Each retry re-enters `llm_runner.chat`, so a
per-account limit stays soft.

Constraints preserved, all pinned by tests:

* **One ledger row per logical call, not per try.** A 429 incurred no provider-side usage, so a row
  per try would invent a measurement to go with it. The failing logical call books exactly one
  `status="error"` row.
* **Tri-state money.** The exhausted-ladder row carries `cost_usd NULL` (UNMEASURED), asserted
  `is None`, never `0.0`.
* **Fail closed.** An exhausted ladder still raises, so a rate limit can never become a graded zero.
* **No import cycle.** The ladder lives in `kb/ask.py`, which already imports `llm_runner`; the
  `runner -> llm_runner` edge (`kb/runner.py:41`) is respected, and `llm_runner` is not modified.

Five new tests in `kb/tests/test_p7_ask.py`: `test_a_rate_limit_is_retried_instead_of_failing_the_logical_call`
(one retry recovers, one `ok` row), `test_a_5xx_is_retried_and_an_exhausted_ladder_still_fails_closed`
(exactly `KB_RETRY_ATTEMPTS` tries, one UNMEASURED error row, default restored), and
`test_a_permanent_error_is_not_retried` (400 fails on try 1), plus the admission predicate and the
bounded backoff curve.

## Defect 42 -- `kb/p7_analyst.py` had no `__main__` guard

The module defined `main()` but no `if __name__ == "__main__":` guard, so
`python kb/p7_analyst.py --backtest ...` exited 0 having run nothing and wrote no artefact, while
`p7_report --backtest` graded it `present: False`. Every other kb entry point carries the guard, and
the tests call `P.main([...])` in-process, so the gap was invisible to the suite. Guard added; an AST
test asserts the CLI is reachable as a script and that no kb entry point with a `main` lacks a guard.

## Scrutiny owed before C2: the 858 survivors carrying `q == 0.0`

`kb/state/p7/discovery.json` keeps 294,440 survivors, of which 1,261 are hypothesis-tested
(`lead_lag` 9 + `comovement` 1,252). **858 of those 1,261 carry `q == 0.0` exactly.** Verified as
**legitimate underflow, not a defect and not a clamp**:

* All 858 also carry `p == 0.0` exactly, and zero of them carry `q == 0.0` with `p > 0` -- so the two
  are the same number, not a rounded p.
* Their `|stat|` is **stronger** than the 403 survivors with `q > 0`: min `0.4053`, median `0.7562`,
  max `1.0000` (vs min `0.2602`, median `0.3812`, max `0.6796`). The `q == 0.0` group is the
  near-perfect-correlation tail, not a broken-read tail.
* `n` is 28-99 for both groups (median 64), so they are not tiny-sample artefacts.
* `scipy.stats.pearsonr` on a near-perfect correlation underflows to exactly `p == 0.0`
  (reproduced: `r 0.9999999999999997 -> p 0.0`), and BH of a `0.0` p returns `0.0`.
* **Defect 9's fix is what makes this safe.** Selection splits on `kind`, not on the value
  `p == 0.0`: every `lead_lag`/`comovement` row goes through the BH family, so a `q == 0.0` here is a
  *computed* BH return value, not the old free pass. `fdr_max_seen` reads a maximum of `0.049834`
  over all tested survivors, under the frozen `discovered_links_fdr_max 0.10`.

## P7 discovery slice -- PASSED (real data)

`kb/state/p7/discovery.json`, built `2026-11-17T09:39:46`, wall 918.1 s, $0 spend:
`series 2901, domains 11, tests 298550, stat_tests 5371, survivors 294440`,
`by_kind {lead_lag 9, comovement 1252, bridge 0, event 293179, claims 0}`, `findings 30`,
`questions 20, questions_graded 20`, `fdr_max 0.049834`, `oos_checked True`, `multihop_f1 1.0`,
`pass True`. Two consecutive real runs printed identical counts and all four arms `ok`; the artefact
differs only in `built_at`/`wall_seconds` (determinism fix, `ab94c08878`).

**Honest caveat owed to C2:** `multihop_f1: 1.0` is **not** a strong result. Gold and answer share the
same deterministic recomputation of the numeric slots, and over the 20 discovery questions the
component coverage is `{price 20, n_docs 20, date 20, publishers 13}` with all 20 graded F1 at `1.0`;
only the live publisher re-query makes the third component non-free.

**Empty `bridge`/`claims` pool, root cause proven:** `kb/p2_series.py:394` hardcodes `None` for
`series.entity_ids` (`SELECT count(*) FROM series WHERE entity_ids IS NOT NULL` = 0 of 29,827), so
`bridges()` skips every row. Documented honestly in the `kb/p7_discovery.py` docstring per task §3
rule 9. The two descriptive kinds therefore contribute 0 rows to the survivor pool.

## Defect 45 -- the analyst instrument was dropping faithful prose (fixed before rubric attempt 3)

The first two rubric attempts were **not** a measurement of the analyst; they were a measurement of a
broken instrument. `evidence_numbers(inds)` built the "have" pool from indicator *values* only, but
`_evidence_lines` -- the block the writer is actually *shown* -- also prints `period_to` dates
(`2021-08-16`), book-quote figures (`$14,000`) and ledger hit-rate ratios. Any sentence echoing one of
those readable, cited numbers failed `A.number_ok`, every sentence in the answer was dropped, and the
record was relabelled `not_in_data`. The gate read that as "the analyst found nothing in the data".

Fixed in `kb/p7_analyst.py` (`bad2ddca4d`): the pool is now `shown_numbers(inds, rules, ledger)`,
which is `evidence_numbers(...)` **plus** every number in the cite-stripped evidence block, so the
pool is symmetric with what the writer sees. Cite-handle hex is deliberately *not* pooled. Three
sub-arms closed: the widened pool; the deliberate hex exclusion; and `check_analyst` no longer
clobbering a writer's explicit `not_enough_data` abstention with `not_in_data`
(`parsed["all_sentences_dropped"]` now separates "produced sentences that were all dropped" from
"parsed no sentences at all").

Falsifiability held after widening: fabricated `999.5`/`7777777`, a 400-digit unreadable literal, and
off-pool values are still rejected; the cite hex `45521.0`/`76592.0` is absent from the pool while a
shown `8500.0` is present. Full bundle green (639 tests).

Live verification on the exact 14 questions attempt 2 scored non-`ok`
(`kb/state/tmp/p7_smoke.py`, no gate value read): **13/14 now `ok`**, 0/14 before; the single miss
(`A-005 vlcc`) was `HTTP 429` from the router, not a data failure. Drops are now mostly 0; `A-011` and
`A-012` each retain one honest `number_not_in_evidence`. Wall 525 s, $0.0089.

## Defect 43 -- inline `CONFIDENCE:`/`COUNTER_ARGUMENT:` parses as absent, not empty

`glm-5.3` (the escalation model) emits `CONFIDENCE: 0.6` on the same line as the preceding text rather
than on its own line. The parser only matched the own-line form, so `confidence` came back `None` and
the whole answer was scored `malformed` -- while the answer's graded fields were fine. The same
escalation path also hit a hardcoded 900-token ceiling and silently truncated. Fixed
(`e51521641a`): inline-format recovery for both fields, `COMPOSER_MAX_TOKENS = 1600`, and a
`output_truncated(usage, max_tokens)` predicate that records `parsed["truncated"]` per attempt. The
`None`-not-clamp rule is preserved: an absent or off-scale confidence still yields `None` ⇒
`malformed`, so `CONFIDENCE: nan` can never score maximum.

Attempt-2 artefact provenance was verified **pre-fix** by key inspection: all 14 non-`ok` items carry
`trunc_key=False`, `dropped=0`, `escalated=True`, `model='glm-5.3'`, `confidence=None`, i.e. they ran
before both Defect 43 and Defect 45. The two `error` items (`A-017`, `A-020`) have
`dropped=None`/`model=None` -- plain 429s.

## Defect 49 -- the discovery write is now atomic, streamed and memory-relieved

`--write` re-run #1 and #2 both died on this 7.7 GB host (549-696 MB free): a DuckDB WAL
`Allocation failure` at the in-loop insert, then `OutOfMemoryException` at a single 294k-row
`executemany`. Both left `discovered_link` holding a **partial** survivor set while `main()` exited
non-zero, and `written == survivors` is a §12 gate arm -- so a truncated table was indistinguishable
from a complete one.

Probes first (`kb/state/tmp/p7d_bulk_probe.py`, scratch DB, 294,440 synthetic rows):
`single-executemany ok 284.6 s`, `chunked-5000 ok 365.8 s`, `chunked-1000 ok 305.8 s`, all
294,440 rows -- so the insert *shape* was never the failure; the pressure was process-level. A
stage-table rename swap was tried and rejected (DuckDB `NotImplementedException` on `CREATE TABLE
stage (LIKE live)`; explicit-DDL + in-transaction rename committed but produced an **empty** table).

Fix (`b3346934d2`, five limbs): one explicit transaction around DDL + DELETE + inserts so a failure
rolls back to the previous complete set; `checkpoint_threshold` raised to 1GB for the write and
`CHECKPOINT` deferred past COMMIT (the stock 16 MiB autocheckpoint was firing *inside* the loop);
inserts streamed in 5,000-row chunks; the two dead test-list generations plus `kept` dropped after
their last use (`survive` hands back references and `add_ids` deep-copies them, so three generations
of the 294,440-row set were live at once); and the threshold restore guarded like the raise so an
older backend that rejects the setting still completes a committed write.

Measured on re-run #3 (PID 31128, peak working set 885 MB): `counts.written 294440 == survivors
294440`, `fdr_max 0.049834`, `oos_checked True`, `multihop_f1 1.0`, all four frozen arms `ok`, wall
894.1 s. `discovered_link` now holds 294,440 rows, **all `label='computed'`** (event 293,179,
comovement 1,252, lead_lag 9), replacing the stale 36,008-row partial. No verdict moved: every
reported figure is identical to the earlier PASSED as-built artefact. 3 new tests (32 in the suite).

## Spend

Ledger-measured (`kb/state/ledger.sqlite`, table `jobs`, via `runner.spent_exact()`), **$40.684272**
of the frozen $82 pipeline cap ($95 authorized operationally by the owner for downstream phases; the
frozen `gates.yaml` value is untouched). Discovery and the write itself cost $0 (pure DuckDB/SQL +
local statistics). Still UNMEASURED, never a fabricated `$0.0000`: `p7_judge`, `p7_rubric`, `p7_eval`,
`p7_backtest` -- those passes have no completed run yet.

## P6 summary -- PASSED on attempt 3 (2026-12-02)

`kb/reports/P6.json`, wall 3,285.9 s, `spend_usd 3.206642`, `gate_passed true`:
judge `sampled 60, graded 60, ungraded 0, mean_score 0.9833, faithful_rate 0.9833`, seed 706797773;
`number_check.pass_rate 1.0` with an independent recount `{sentences 14414, number_failures 0,
unknown_cites 0}` == `counts.sentences`. Attempts 1 and 2 FAILED and stay on the record (Defect 47:
published-surface number check; Defect 47b: judge evidence field of view). The lone 0.0
(`n:22f79cf6da920f55`, `coal|month|2017-02`, verdict `unsupported`, citing `claim:c:0ea6670db83141f6`,
which `docs/GRAPHRAG_BUILD_PLAN.md:456` admits) is kept visible rather than re-run away.

P6 no longer holds the DuckDB write lock; the discovery write above has since completed. The external
router rate limit -- not local contention -- remains the real constraint on the paid P7 slices.

## P7 rubric -- attempt 3 FAILED, 3-attempt budget exhausted, §6 stop (2026-12-02)

`kb/state/p7/rubric.json` (also `kb/reports/p7_rubric.json`), wall 2,497.1 s:
`pass False`, `questions 30, graded 29, mean 0.9914`, target 0.80.

```
counts      {questions 30, ok 29, graded 29, failures 0, not_enough_data 1, not_in_data 0,
             malformed 0, error 0, ungraded_ok 0, judge_error 0, buckets_sum 30, balanced True}
field_means {facts_cited 1.0, indicators_correct 1.0, judgment_reasoned 0.9655,
             counter_argument_present 1.0}
failures    []
```

The **mean cleared the frozen 0.80 by 0.19**; the arm fails on its second limb,
`graded >= analyst_mode_questions (30)` (`kb/p7_report.py:261-272`). With one abstention, `graded` is
capped at 29 by construction, so a single `not_enough_data` fails the gate while every other question
scores at or near 1.0. The sole miss is **`A-024`** (segment `suezmax`, topic `asset_pe`),
`status not_enough_data`, `answer "Not in the data."`, model `DeepSeek-V4.1-Flash`, `escalated False`,
`cost_usd 0.00033`, `judged False`, `score None` -- `kb/p7_rubric.py:questions` puts it at index 22.

**Not a flake.** With `KB_RETRY_ATTEMPTS=6` the ledger showed `p7_ask ok` climbing 15 -> 32 rows with
**zero error rows** (no 429 pollution); a direct probe reproduced `not_enough_data`. The Defect 41
ladder did its job -- attempt 3's abstention is a genuine refusal, not a transport failure.

### Root cause -- instrument alias gap, NOT corpus absence

The earlier "corpus absence" reading is **disproved**. `SEGMENT_ALIASES["suezmax"] = ["suezmax"]`
(`kb/p7_analyst.py:44-63`) matches only 4 priced rows against `v_sale`, so `indicator_asset_pe`'s
`if len(sales) < 5 or ...` limb (`kb/p7_analyst.py:226-236`) returns `insufficient` and the analyst
abstains. The priced tonnage exists and the corpus **itself labels it suezmax** -- chunk evidence:

```
Suez Protopia   | Suezmax | 160,400 DWT | May 2008  | Samsung  | 82.0 | 74.34
Suez Ice Supreme| Suezmax | 146,500 DWT | 2007      | Universal| 56.0 | 58.7
M/T SUEZ ENCHANTED (159,233 dwt, blt 2007 Hyundai Samho/S. Korea, ... ) - Sold for $ 48 mill, note: suezmax
```

`v_sale` carries real `usd_m` prices for them (`SUEZ ENCHANTED` 48.0/48.0/50.0; `Suez Ice Supreme`
56.0/57.0/56.0; `SUEZ PROTOPIA` 82.0 x4; plus `Suezmax Sienna & Cap Felix` 95.0,
`Suezmax Brugge & Brest` 220.0). Measured in-process with the alias monkeypatched at runtime
(`kb/state/tmp/p7r3_alias_measure.py`, no source file edited, gate budget untouched):

| alias set | n_sales | asset_pe | pe_years | secondhand_usd |
|---|---|---|---|---|
| `["suezmax"]` (today) | 4 | insufficient | -- | -- |
| `["suezmax","suez"]` | 22 | ok | 112,971.549 | 53,605,000 |
| `["suezmax","suez max","suez ice","suez protopia","suez enchanted"]` | 14 | ok | 146,469.968 | 69,500,000 |

The binding limb is `len(sales) < 5`, **not** earnings (`suezmax` earnings returns `ok` in the same
probe). A bare `"suez"` is unsafe: it over-matches the utility `GDF Suez North Sea` and the
multi-vessel `FRONT SPARTA / ... / FRONT SUEZ / ...` row, so the explicit word list is the correct
shape. `pe_years` is far above 1 (earnings*365 ~ 1.3 against 53-69 m USD secondhand) -- numerically
extreme but the judge accepted this frame elsewhere in the run.

### Decision this needs (owner)

Attempts 1, 2 and 3 are all FAILED, so §4 step 6 / §6 required a stop: `kb/reports/BLOCKED.md` was written,
committed `02fc751559` and pushed, and the session ended for the owner's call. Any of these lifted the
block, and all three were owner calls:

1. **Approve the alias repair** (explicit suezmax word list above, + a unit test against the real priced
   rows) and re-run the rubric slice -- this is implicitly a **4th attempt**.
2. **Rule that a corpus/alias-driven abstention is an acceptable scope limit** for this arm.
3. **Amend the frozen `analyst_mode_questions 30` / `graded >= 30` operand** -- the only operand here
   that can change a 0.9914 mean into a pass, and the one I will not lower on my own.

**OWNER RULED: option 1** (verbatim in chat): *"Approved: Option 1. Apply the explicit suezmax alias repair
(["suezmax", "suez max", "suez ice", "suez protopia", "suez enchanted"]) in kb/p7_analyst.py with the unit
test on real priced rows, verify A-024 returns ok, then run your authorized 4th attempt on kb/p7_rubric.py
and proceed through backtest, p7_eval --report, p7_report.py, and C2_EVAL.md."* No `*_APPROVED.md` was
created (§5).

### RESOLVED -- attempt 4 PASS (2026-12-02)

Defect 50 repair applied exactly as approved and committed `0319c8f882`; nothing widened beyond the
owner's word list. Real-DB read-only verification: `indicator_asset_pe("suezmax")` `insufficient -> ok`,
`n 4 -> 14`, `secondhand_usd 69,500,000`, `pe_years 58.588`; the `len(sales) < 5` floor is untouched and
still fails closed elsewhere. Tests `kb/tests/test_p7_analyst.py` 46 passed.

```
attempt 4: pass True   questions 30   graded 30   mean 0.9667   target 0.8   wall 1937.7 s
counts     {ok 30, graded 30, failures 0, not_enough_data 0, not_in_data 0, malformed 0, error 0,
            ungraded_ok 0, judge_error 0, balanced True}
field_means{facts_cited 1.0, indicators_correct 0.9333, judgment_reasoned 0.9333,
            counter_argument_present 1.0}
```

`A-024` is now `status ok`, `judged True`, `score 1.0`. The mean is *lower* than attempt 3's 0.9914
because the formerly-excluded abstention is now graded on quality -- the pass is broader, not softer.
Backtest also PASSED (`hit_rate_reported true`, `hit_rate 1.0`, `n 1`, frozen `analyst_backtest_dates 20`,
`spend_usd 0.012001`, exit 0).

Nothing has been silently widened: the alias change is now a real, tested, committed edit, and the frozen
`kb/gates.yaml` remains untouched (no threshold lowered; `analyst_mode_questions` still 30).
