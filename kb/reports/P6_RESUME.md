# P6 RESUME STATE — CLOSED 2026-12-02, gate PASSED on attempt 3

## P6 IS DONE — gate passed, artefacts written

- **Attempt 3 (last of 3) PASSED.** `python -X utf8 kb/p6_summary.py --judge --report` -> exit 0,
  `gate_passed true`, wall 3,285.9 s, spend `$3.206642`.
- `faithful_rate 0.9833` (59/60) `>= 0.95`; `graded 60`, `ungraded 0`, `ungraded_rate 0.0`;
  `number_check.pass_rate 1.0` (recount `14414 == counts.sentences`, 0 failures, 0 unknown).
- `sampled 60`, `seed 706797773` == `tripwire.seed_for("P6")`; sample list reproducible from the index.
- One residual judge `0.0`: `n:22f79cf6da920f55` (`coal|month|2017-02`), `verdict unsupported`,
  `error null` — a `claim:`-first summary, same strictness class as Defect 47b. Kept visible; the arm
  passes with it. **No re-run** (budget exhausted, threshold not lowered).
- History preserved: attempt 1 FAILED number arm (`0.986241`, Defect 47); attempt 2 FAILED judge arm
  (`0.9333`, Defect 47b). Attempts 1 and 2 remain on the record in STATUS.md.
- **Next phase is P7, not P6.** See "POST-P6 QUEUE" below.

## Attempt-3 procedure notes (lessons that cost nothing)

- `--report` alone does NOT run the gate: `p6_summary.py:1620` `judge = run_judge(index) if args.judge
  else None`. A bare `--report` writes `judge {sampled 0}`, exits 1, spends nothing — a wiring check,
  not an attempt. Always `--judge --report`.
- `counts.sentences` is live (14,405 -> 14,406 -> 14,414): the number arm reads observation/event/claim
  evidence live from the corpus while upstream auto-poll advances it. Assert the recount equals the
  current `counts.sentences`; never a remembered literal.
- Same seed, different sample: `judge_sample` is `sorted(index)` then `Random(seed).sample`; the ok-node
  index grew 4,728 -> 4,810, so a new subset is correct, not resampling. Verified by recomputing
  `judge_sample(load_index(), 60, seed_for("P6"))` == the artefact's row list exactly.

## Where P6 stood before attempt 3 (historical)

- Gate: `P6` — **2 of 3 attempts used**. Attempt 3 NOT run (owner paused before paid work).
  - Attempt 1 FAILED `summary_number_check_rate` 0.986241 < 1.0  -> Defect 47 (number arm).
  - Attempt 2 FAILED `summary_faithfulness_judge` `faithful_rate` 0.9333 < 0.95 -> Defect 47b (judge arm).
- Both fixes are now written, unit-tested and committed as WIP. Neither has been gate-run.
- `kb/reports/P6.json` + `P6.md` on disk still hold **attempt 2** numbers (a FAIL). Untracked.
- Defect 48 (non-paid, 2026-12-02): the gate compared three **literals** instead of reading
  `kb/gates.yaml`. Fixed; resolved values identical (`0.95 / 60 / 1.0`), verdict arithmetic unchanged,
  `kb/gates.yaml` unedited.

## Committed this pause

`kb/p6_summary.py` + `kb/tests/test_p6_summary.py` only. `75 passed`, full suite `658 passed`,
`tripwire clean`.

### Defect 47 (number arm, attempt 1)
- `published_number_check(path=None)` re-derives the contract over `nodes.jsonl` (latest-wins, append-only, authoritative) instead of `tree.json` (`ok` nodes only, `sentences` stripped).
- `number_check_rate(build, published=None)` reads the independent recount and returns `None` (fail closed) when it disagrees with `counts["sentences"]`.
- `validate_sentences(..., additional_evidence=)` resolves child-pack citations; `no_number_sentence_ok` is a KEEP tally; `drop_totals` / `_accumulate_drops` / `dropped_breakdown` skip keep-tallies so the ledger stays conserved (`kept + sum(drops.values()) == len(candidates)`).
- Result measured before the fix: published surface `pass_rate 1.0`, 0 number failures, 0 unknown cites; rejections 29 candidate-level (`number_not_in_evidence` 23, `unknown_cite` 6).

### Defect 47b (judge arm, attempt 2) — UNVERIFIED against the gate
Instrument defect, not a threshold issue. Three sub-causes, each contradicting the frozen Plan:
1. **Scope.** `run_judge` rendered `node["evidence"]` alone = the parent's capped `ev_top` (`PARENT_TOP` 10). The writer prompt (`writer_messages`, Plan:454-455) lists every usable child summary and says "their citations stay valid; reuse them", and BOTH `validate_sentences(additional_evidence=)` and `published_number_check` already accept child-pack cites. The judge was grading a strictly narrower surface than the writer was given.
   - Fix: new `judge_evidence(node, nodes)` returns own pack + child packs (`nodes` resolved via `load_nodes` on `node["children"]`), own first, de-duped by `kind:ref` (own wins). `run_judge` loads the sampled parents' children (`kids = {...} - set(ids)`) so the map exists at judge time. Childless node -> own pack unchanged (leaf grading bit-identical).
   - Measured case `n:e8e054dffb89ca9d` (demolition/year/2012): own 10, judge surface now 29, **5 newly resolved**, 0 unresolved. Preflight: `+1/60` -> `faithful_rate` 0.9333 -> 0.95 exactly.
2. **`claim:`-kind evidence rejected.** `n:6a20f1a5114a43ab` (own 2, judge 2) and `n:dd85fb59f990030e` (own 2, judge 2) cite `claim:c:...` whose text IS the claim; `n:f62e6747f91e6215` judge said "cites a 'forecast claim' instead of provided evidence chunks" though Plan:456 admits `claim_id` cites. Fix: `JUDGE_PROMPT` now states the EVIDENCE block may hold `obs:`/`chunk:`/`claim:` and child packs, that a `claim:` (incl. quoted forecast) is citable evidence, that wording differences are not "unsupported", and that a changed/reversed number is.
3. **Genuine writer faults — must stay visible, NOT papered over.** `n:ed8a3f1143f52a43` (mr_lr/month/2023-08) claims tonnage "rose 5.573 -> 4.647" (actually a decrease) + corrupt literal `legend9.915`; `n:c5ce9104c7590bb1` and `n:d7c912266522dd51` are paraphrase/qualifier losses. Preflight shows all three get **no** extra evidence from the scope fix (`newly_resolved=0`).

### Frozen operands — untouched, and now actually READ
`sampled 60`, `seed 706797773`, sample ids, `JUDGE_MODEL` Gemma-4-31B-IT / `JUDGE_FALLBACK_MODEL` Qwen3.8-27B, scores 1.0/0.5/0.0, thresholds 1.0 / 0.95 / 60 (`kb/gates.yaml` frozen on main 2026-11-08). `kb/gates.yaml`, `kb/gates.py` unmodified.

### Defect 48 (gate plumbing, 2026-12-02, non-paid)
`docs/GRAPHRAG_AGENT_TASK.md:254`: "Gate scripts must read thresholds from that file, never hard-code them." P6 hardcoded all three (`faithful_rate >= 0.95`, `MIN_JUDGE_NODES = 60`, `nc_rate == 1.0`), so the freeze never reached this slice. Now:
- `import gates as G`; `MIN_FAITHFUL_RATE = G.threshold("P6", "summary_faithfulness_judge")`, `MIN_JUDGE_NODES = G.count_threshold("P6", "summary_nodes_judged")`, `REQUIRED_NUMBER_CHECK_RATE = G.threshold("P6", "summary_number_check_rate")`.
- `gate_passed` compares those constants `None`-guarded (an unreadable arm fails closed; it must not raise `TypeError`).
- New `frozen_gates` report field echoes the operands the verdict was read against.
- Verified unchanged verdict: reads resolve to `0.95 / 60 / 1.0` -> attempt 2's `0.9333 < 0.95` ⇒ `gate_passed false` still.
- Tests: `test_p6_gate_arms_come_from_the_frozen_gate_file`, `test_p6_gate_arms_follow_the_frozen_file_when_it_changes` (doctors a temp yaml + reloads in a subprocess), `test_p6_verdict_follows_the_frozen_file_not_a_value_equal_literal` (verdict-flip probe), `test_p6_gate_fails_closed_when_a_frozen_arm_is_unreadable`, `test_p6_gate_fails_closed_on_a_poisoned_frozen_value` (`inf`/`true`/`'1.0'`/`60.5`/missing key), `test_p6_gate_echoes_the_frozen_arms_it_was_read_against`. Mutation-proved 5/5 (any reverted operand or comparison literal fails the module).

### Tests added (75 pass)
`test_judge_evidence_adds_child_packs_the_writer_was_shown`, `..._keeps_own_pack_first_and_never_lets_a_child_shadow_it`, `..._is_the_own_pack_for_a_leafless_node_and_tolerates_a_missing_child`, `test_run_judge_shows_the_judge_a_cited_child_pack`, `test_run_judge_sample_and_seed_are_unchanged_by_the_evidence_fix`, `test_judge_prompt_admits_claim_and_forecast_evidence`, plus the Defect 47 number-arm additions and the five Defect 48 gate-plumbing tests. Existing `test_run_judge_streams_evidence_and_scores` still asserts own-only `ev` for a childless node -> stays valid post-fix.

## NEXT COMMAND (paid; attempt 3, LAST of 3)

```
cd C:\Users\Dell\Github\Shipping
python -X utf8 kb/tripwire.py
python -X utf8 kb/p6_summary.py --judge --report
```

**`--report` ALONE DOES NOT RUN THE GATE.** `p6_summary.py:1620` reads
`judge = run_judge(index) if args.judge else None`, so a bare `--report` writes `judge {sampled 0}`
and exits 1 without sampling or spending — not an attempt, consumes no budget. The first post-resume
`--report`-only run did exactly that (spend flat `$40.676931`, 1 paid writer call `$0.000148`) and is
recorded in STATUS.md as a wiring check, not a gate attempt. Always pass `--judge --report`.

Then read `kb/reports/P6.json`: require `gate_passed true`, i.e.
`judge.faithful_rate >= 0.95`, `judge.graded == 60`, `judge.ungraded == 0`,
`number_check.pass_rate == 1.0` (recount: `sentences == counts.sentences`, 0 failures, 0 unknown).
`counts.sentences` moved 14405 -> 14406 between attempts because it counts **live** corpus evidence
(upstream auto-poll advances it) — a count shift is not a slice cut; assert the recount matches
`counts.sentences`, not a remembered literal.

Watch: the judge now sees up to ~3x more evidence text per parent -> per-call input tokens and wall time rise. Expect roughly attempt-2 cost (attempt 1/2 ≈ $3.19 incl. writer rebuild; attempt 3 measured with `phase_spend_usd()`). Cap 82, owner-authorized raise to 95.

If attempt 3 FAILS: gate-fail budget exhausted (3/3) -> per §6 write `kb/reports/BLOCKED.md`, commit, push, end session. **Do not lower the threshold.**

## After P6 passes (queue, in order, all paid except noted)

1. Commit + push `kb/p6_summary.py`, `kb/tests/test_p6_summary.py`, `kb/reports/P6.json`, `kb/reports/P6.md`, `kb/reports/STATUS.md`.
2. `python kb/p7_discovery.py --write --report --out kb/state/p7/discovery.json` — artefact is STALE (pre-Defect-46). Needs the DuckDB write lock, so P6 must be idle. Verify `multihop_f1`, `fdr_max < 0.10`, `oos_checked`, `questions_graded == 20`, `hops_ok`, `counts["written"] == 294440`, `pass true`; then `python kb/state/tmp/t30.py` -> expect **0** same-row pairs in top 30.
3. `python kb/p7_rubric.py --report --out kb/state/p7/rubric.json` — analyst_mode_rubric attempt 3 (LAST). Need `graded == 30`, `ungraded_ok == 0`, `mean >= 0.8`, `pass true`. Serialize after P6.
4. `python kb/p7_analyst.py --backtest --segment capesize --dates 20 --out kb/state/p7/backtest.json` -> `dates >= 20`, `hit_rate_reported true`.
5. `python kb/p7_eval.py --report` -> `kb/state/p7/eval.json` + `kb/reports/p7_eval.json`/`.md` (250 gold items, long + paid).
6. `python kb/p7_report.py` -> `kb/reports/p7.json`/`p7.md` (all 14 frozen P7 keys).
7. Finish `kb/reports/STATUS.md` (P6 attempts 1+2, Defect 47, Defect 47b's three sub-causes + the verbatim-support evidence, P7 discovery PASS + determinism, rubric attempts 1+2, Defect 46 caveat). Update `kb/reports/P7_STATUS_NOTE.md` spend/counts.
8. **C2 (§5 checkpoint):** write `kb/reports/C2_EVAL.md` (top-30 discovery findings + evidence + honesty caveat), commit, push, **end turn and wait for the owner's chat message**. Never create `*_APPROVED.md`. P8/release only after approval.

## Open hygiene items at this pause

- Tripwire needs re-running before push (green at this write: `tripwire clean`, `behind 0` after merging upstream `origin/main`; upstream auto-polls ~10 min and dirties `data/ffa_live/**` -> fetch + merge, resolve `data/**` conflicts with `git checkout --theirs`).
- Untracked, decide whether to commit: `kb/reports/P6.json`, `kb/reports/P6.md`, `kb/reports/P7_STATUS_NOTE.md`, `kb/reports/p7_discovery.json` (101 MB), `kb/reports/p7_rubric.json`.
- Excused non-mine modification: `data/extracted/llamaparse_banchero/_run_state.json`.
- Scratch probes (gitignored, read-only): `kb/state/tmp/judge_surface_preflight.py`, `judge_fail_dump.py`, `judge_cited_items.py`, `judge_verbatim_probe.py`, `p6fix_probe.py`.
- Spend at pause: real pipeline ~$39.78 (`runner.spent_exact()`), plus P6 judge attempts; measured `p6_summary 2.2995`, `p6_judge 0.0001327`, `p7_ask 0.4562`.
