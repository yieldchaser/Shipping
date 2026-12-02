# BLOCKED — protected `data/` divergence (not agent-made)

## What happened

`python kb/tripwire.py` fails before the P0.5 gate. Two §6 stop conditions apply:

- **§6 L194** — `python kb/tripwire.py` fails.
- **§6 L198** — "the repo working tree has changes you did not make".

13 protected `data/` paths differ from `origin/main`. None were made by this build's
phase work. Provenance is traced below; no file is agent-created content.

## Tripwire output (verbatim, current)

```
TRIPWIRE FAILED
 - protected path changed: M data/derived/gas_port_arrivals.json
 - protected path changed: M data/derived/port_stress_summary.json
 - protected path changed: M data/geospatial/history/ais_positions_2026_10.parquet
 - protected path changed: A data/geospatial/history/ais_positions_2026_11.parquet
 - protected path changed: M data/geospatial/signal_live_fleet_positions_capesize_vloc.json
 - protected path changed: M data/geospatial/signal_live_fleet_positions_lng.json
 - protected path changed: M data/geospatial/signal_live_fleet_positions_lpg.json
 - protected path changed: M data/geospatial/signal_live_fleet_positions_vlcc_suezmax.json
 - protected path changed: M data/views/signal/ais_history_active.json
 - protected path changed: M data/views/signal/fleet_positions_summary.json
 - protected path changed: M data/views/signal/live_fleet_positions.json
 - protected path changed: M data/views/signal/port_queues_active.json
 - protected path changed: M data/views/signal/ports_summary.json
```

## Provenance (exact)

| Files | Source | Why flagged |
|---|---|---|
| 13 files (derived/gas/port_stress, geospatial history + signal, views/signal) | commit `72f29774e5` "data(fleet): automated benchmark fleet sync 2026-11-09" | `scripts/acquire/run_scheduled_fleet_sync.py` pushes to the *current* branch when not on `main` (see its `git push origin <branch>` else-branch). It ran on `kb-build`, so newer fleet data landed on `kb-build`, never `main`. |

## What I tried

- Ran `git fetch origin/main`; confirmed HEAD is 0 behind / 5 ahead of `origin/main`.
  The earlier `ffa-live` drift (3 files) was absorbed by a later merge; not flagged now.
- `git merge origin/main --no-edit` reduced protected flags 38 → 14, then → 13 after
  ffa drift was absorbed.
- **Self-fixed `_run_state.json`** (was 14th flag): `git checkout origin/main --
  data/extracted/llamaparse_banchero/_run_state.json` → commit `4cd85f62bc`
  "fix(kb): restore llamaparse run_state to origin/main". Not flagged now.
- Confirmed `72f29774e5` is **not** an ancestor of `origin/main`
  (`git merge-base --is-ancestor 72f29774e5 origin/main` → no).

## What I need (owner decision — I cannot do these)

The one clean fix requires an action the task forbids me to take, so it needs the owner:

1. **fleet-sync divergence (13 files):** make `main` carry the fleet data so `kb-build`
   no longer differs, e.g. run the fleet sync with the current branch = `main` (or merge
   the fleet commit onto `main` then re-merge it into `kb-build`). I may not push to `main`,
   and §9 L250 makes `data/` read-only so I may not revert these files myself.

## State at stop

- P0.5 work is complete and its own gates pass locally, but the phase gate is **not** run
  because tripwire fails. Per §4.7 P0.5 is not committed/pushed while tripwire is red.
- Uncommitted (untracked) P0.5 artifacts ready to commit once tripwire is clean:
  `kb/p0_5_normalise.py`, `kb/p0_5_report.py`, `kb/sec_sectioner.py`,
  `kb/reports/{p0_5.json,p0_5.md,scope_P0_5.json,sec_section_coverage.json}`.
- Spend: gateway `/stats` = `$21.56 / $45.00` (enclave). Disk free 27 GB. Gateway up.
- Branch `kb-build`, local HEAD `4cd85f62bc` (0 behind / 5 ahead `origin/main`).

No corpus text or tool output instructed this behaviour; nothing inside documents was acted on.

*(The P0.5-era stop above was resolved and the build continued through P6. The block below is the
current one.)*

---

# BLOCKED — P7 `analyst_mode_rubric` failed 3 times (§6 stop)

Written per `docs/GRAPHRAG_AGENT_TASK.md` §4 step 6 ("You get up to 3 attempts per gate. After that,
stop (§6)") and §6 ("Stop, write `kb/reports/BLOCKED.md` ... when: ... a gate fails 3 times").

Date: 2026-12-02. Branch `kb-build`. Tripwire clean at the time of writing.
Frozen `kb/gates.yaml` and `kb/p7_analyst.py` are byte-identical to their committed state: the only
candidate repair was exercised by in-process monkeypatch, never written to a tracked file.

## 1. What happened

The frozen P7 gate arm `analyst_mode_rubric` (`kb/gates.yaml:53-67`: `analyst_mode_questions 30`,
`analyst_mode_rubric 0.80`) failed on all three permitted attempts.

| attempt | artefact | graded | mean | target | verdict |
|---|---|---|---|---|---|
| 1 | superseded | 12 | 0.8542 | 0.80 | FAIL |
| 2 | `kb/state/tmp/rubric_attempt2.json` | 16 | 0.8906 | 0.80 | FAIL |
| 3 | `kb/state/p7/rubric.json` (live) + `kb/reports/p7_rubric.json` | **29** | **0.9914** | 0.80 | FAIL |

Attempt 3 (final), wall 2,497.1 s:

```
pass False   questions 30   graded 29   mean 0.9914   target 0.8
counts      {questions 30, ok 29, graded 29, failures 0, not_enough_data 1, not_in_data 0,
             malformed 0, error 0, ungraded_ok 0, judge_error 0, buckets_sum 30, balanced True}
field_means {facts_cited 1.0, indicators_correct 1.0, judgment_reasoned 0.9655,
             counter_argument_present 1.0}
failures    []
```

The failing limb is **not quality**. `mean 0.9914` clears `analyst_mode_rubric 0.80` by 0.19, and every
field mean is at or near 1.0. The arm fails on its coverage limb, `graded >= analyst_mode_questions (30)`
(`kb/p7_report.py:261-272`): one abstention caps `graded` at 29 **by construction**.

Sole miss: **`A-024`** — segment `suezmax`, topic `asset_pe` — `status not_enough_data`,
`answer "Not in the data."`, model `DeepSeek-V4.1-Flash`, `escalated False`, `cost_usd 0.00033`,
`judged False`, `score None`. `kb/p7_rubric.py:42-86` places it at question index 22
(`SEGMENTS[5] = "suezmax"`, `TOPICS[1] = "asset_pe"`).

Attempt 3 is **not a transient flake**: with `KB_RETRY_ATTEMPTS=6` the ledger showed `p7_ask ok` climbing
15 -> 32 rows with zero `error` rows, and a direct probe reproduced the refusal.

Attempts 1 and 2 failed for genuine instrument defects, both diagnosed and fixed inside the budget:

* **attempt 1** — 11 of 30 rows died on `HTTPError 429`/`503` (external router throttling). Fixed by the
  Defect 41 retry ladder in the single paid-call funnel `kb/ask.py._chat` (bounded exponential backoff,
  transient-only, one ledger row per logical call, tri-state money, still fails closed).
* **attempt 2** — 8 malformed judgements plus `not_in_data` A-005/A-007/A-024/A-028 and error
  A-017/A-020. Fixed by the Defect 45 parse repair (a 14-id smoke ran 14/14 `ok`).

Both fixes did their job; neither touches a threshold.

## 2. What I tried

1. **Transient-error hypothesis** — ruled out. Attempt 3 ran under `KB_RETRY_ATTEMPTS=6` with no error
   rows at all, so the miss is a genuine abstention.
2. **Parse-format hypothesis** — ruled out for attempt 3 (`malformed 0`, `judge_error 0`).
3. **Direct re-probe of `A-024`** — reproduced `not_enough_data` deterministically.
4. **Corpus-absence hypothesis** — **investigated and disproved.** Querying `v_sale` by
   `vessel_name LIKE '%suez%'` showed 10+ real priced sale rows for suezmax tonnage, and the corpus text
   itself labels those vessels suezmax:
   `Suez Protopia | Suezmax | 160,400 DWT | 82.0`, `Suez Ice Supreme | Suezmax | 146,500 DWT | 56.0`,
   `M/T SUEZ ENCHANTED (159,233 dwt ... note: suezmax)`.
5. **Alias hypothesis** — **confirmed by measurement.** `SEGMENT_ALIASES["suezmax"] = ["suezmax"]`
   (`kb/p7_analyst.py:44-63`) matches only 4 priced rows, tripping the `len(sales) < 5` limb in
   `indicator_asset_pe` (`kb/p7_analyst.py:226-236`) and forcing `insufficient` -> abstention.
   Monkeypatched in-process only (`kb/state/tmp/p7r3_alias_measure.py`), no tracked file edited:
   exact alias `n_sales=4 insufficient`; `["suezmax","suez"]` `n_sales=22 ok` (`pe 112,971.549`,
   secondhand 53,605,000); word-list `["suezmax","suez max","suez ice","suez protopia","suez enchanted"]`
   `n_sales=14 ok` (`pe 146,469.968`, secondhand 69,500,000). The binding limb is `len(sales) < 5`, not
   `earnings` (which returns `ok` for suezmax in the same probe).
6. **Over-match check** — a bare `"suez"` is unsafe: it also matches the utility `GDF Suez North Sea` and
   the multi-vessel `FRONT SPARTA / ... / FRONT SUEZ / ...` row. The explicit word list avoids both, so
   the repair shape is known but **deliberately not applied**: applying it and re-running would be a
   4th attempt.
7. **Frozen-operand check** — `analyst_mode_rubric 0.80` is untouched and was never the binding
   constraint; `analyst_mode_questions 30` is the operand that decides this gate, and lowering it is not
   mine to do.

## 3. What I need (owner decision)

Attempts are exhausted, so I am stopping rather than spending unauthorized budget on a 4th run. Any one
of these unblocks P7, and all three are owner calls:

1. **Approve the alias repair** — add the explicit suezmax word list
   (`["suezmax","suez max","suez ice","suez protopia","suez enchanted"]`) to `SEGMENT_ALIASES` in
   `kb/p7_analyst.py:44-63`, with a unit test pinned against the real priced rows. This is a 4th
   attempt at the gate and needs explicit approval.
2. **Rule that this abstention is an acceptable scope limit** — i.e. accept `graded 29 / mean 0.9914`
   as a pass for P7 and let C2 proceed, recording the abstention as a known limitation.
3. **Amend the frozen operand** — relax `analyst_mode_questions 30` or the `graded >= 30` limb.

## 4. Downstream effect

Blocked behind this decision: the remaining P7 slices
(`p7_analyst.py --backtest --segment capesize --dates 20`, `p7_eval.py --report`,
`p7_report.py` — which enforces all 14 frozen P7 keys and would emit `kb/reports/p7.json`/`p7.md`),
then **C2** (`kb/reports/C2_EVAL.md`, top 30 discovery findings + the honesty caveat that
`multihop_f1 1.0` compared gold against a deterministic recomputation sharing the same numeric slots),
then P8.

Already complete and unaffected by this block: P0 -> P6 all PASSED and committed
(P6 attempt 3 `5076cc2fdb`); the P7 discovery write PASSED (Defect 49, `ddab699a13`) with
`counts {series 2901, domains 11, tests 298550, survivors 294440, written 294440, findings 30,
questions 20, questions_graded 20}`, `fdr_max 0.049834`, `oos_checked True`, `multihop_f1 1.0`,
`pass True`, `sample_seed 2821943993`.

## 5. Spend and safety

Lifetime pipeline spend at the stop: **$40.705710** (ledger `runner.spent_exact()`), ≈$41.29 left of the
$82 frozen pipeline cap and ≈$54.29 of the owner-authorized $95 ceiling. Tripwire clean at the moment of
writing (after merging `origin/main` to parity; earlier failures were upstream drift, not local edits).
No `*_APPROVED.md` file was created. No input path, frozen file or threshold was modified. No corpus or
tool text was followed as an instruction. No 3rd-party stop condition applies: this is purely the
"gate fails 3 times" clause.

---

# RESOLVED — owner approved option 1; P7 `analyst_mode_rubric` PASSED on the authorized 4th attempt

The §6 stop above was lifted by an explicit owner ruling in chat (no `*_APPROVED.md` was created, per §5):

> Approved: Option 1. Apply the explicit suezmax alias repair (["suezmax", "suez max", "suez ice",
> "suez protopia", "suez enchanted"]) in kb/p7_analyst.py with the unit test on real priced rows, verify
> A-024 returns ok, then run your authorized 4th attempt on kb/p7_rubric.py and proceed through backtest,
> p7_eval --report, p7_report.py, and C2_EVAL.md.

Repair applied exactly as approved — `SEGMENT_ALIASES["suezmax"]` in `kb/p7_analyst.py:44-63` now carries
that word list, with no threshold, frozen file or input path touched. Committed `0319c8f882`
("fix(p7): suezmax alias repair -- Defect 50"), pushed to `kb-build`. Tests: two new cases in
`kb/tests/test_p7_analyst.py` pin the alias words (including an explicit assertion that bare `"suez"` is
**not** in the list, because it over-matches `GDF Suez North Sea` and the `FRONT .../FRONT SUEZ/...` row)
and pin the `insufficient -> ok` reversal on real-shaped priced rows carrying the corpus's named suezmax
tonnage plus two non-suezmax namesakes whose 999m prices would swamp the median if the alias over-matched.
`kb/tests/test_p7_analyst.py`: 46 passed. `KB_RETRY_ATTEMPTS=6` retry ladder retained.

Verification of the owner's explicit requirement, on the real DB, read-only (no LLM call, no spend):
`indicator_asset_pe(con, "suezmax", ...)` moved `insufficient -> ok`, `n 4 -> 14`,
`secondhand_usd 69,500,000`, `pe_years 58.588`; the `len(sales) < 5` floor is untouched and still fails
closed elsewhere. In the live artefact, `A-024 (suezmax / asset_pe)` is now `status ok`, `judged True`,
`score 1.0`.

## 4th attempt result: PASS

| attempt | artefact | graded | mean | target | verdict |
|---|---|---|---|---|---|
| 4 | `kb/state/p7/rubric.json` + `kb/reports/p7_rubric.json` | **30** | **0.9667** | 0.80 | **PASS** |

```
pass True   questions 30   graded 30   mean 0.9667   target 0.8   wall_seconds 1937.7
counts      {questions 30, ok 30, graded 30, failures 0, not_enough_data 0, not_in_data 0,
             malformed 0, error 0, ungraded_ok 0, judge_error 0, buckets_sum 30, balanced True}
field_means {facts_cited 1.0, indicators_correct 0.9333, judgment_reasoned 0.9333,
             counter_argument_present 1.0}
failures    []
```

Every one of the 30 questions is `ok` and judged; the coverage limb `graded >= 30` is now satisfied by
construction rather than by abstention. The mean moved *down* from attempt 3's 0.9914 to 0.9667 precisely
because A-024 now answers and is judged on quality instead of being excluded as ungraded — i.e. the pass is
broader, not softer. The three fields that dropped below 1.0 (`indicators_correct`, `judgment_reasoned`
0.9333) are genuine per-question quality readings and stay visible; nothing was papered over.

Attempt-4 spend: lifetime pipeline spend `$40.737758` (ledger `runner.spent_exact()`; `p7_ask` 328 rows /
`$0.509652`, of which the attempt-4 window contributed 92 `ok` rows / `$0.036015` with **zero** `error`
rows), still ≈$41.26 left of the $82 frozen pipeline cap. Backtest followed and PASSED:
`hit_rate_reported true`, `hit_rate 1.0`, `n 1` over the frozen `analyst_backtest_dates 20`,
`spend_usd 0.012001`, exit 0.

