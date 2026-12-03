# C2 evaluation — P7 complete, request to publish the snapshot

Built 2026-12-03T19:35:19 · real pipeline spend $49.4861 of the $82 cap · result **FAIL**.

## 1. Q&A eval (§12 targets)

- exact_match_numeric: 0.44 (target 0.97) — FAIL
- retrieval_recall_at_20: 0.4842 (target 0.85) — FAIL
- multihop_f1: 0.1044 (target 0.75) — FAIL
- refusal_gap_accuracy: 1.0 (target 0.95) — PASS
- faithfulness: 0.5248 (target 0.95) — FAIL

Items in the gold set: 250 (frozen `qa_gold_questions` target 250) — PASS.

## 2. Gold-set additions

- Analyst-mode rubric: 30 questions graded, mean 0.9667 (target 0.8), judge `Gemma-4-31B-IT`.
- Backtest: 20 historical dates, directional hit rate 1.0 (frozen `analyst_backtest_hit_rate_reported` requirement: met).
- Discovery: 30 findings, 20 cross-domain questions needing >= 3 hops, multi-hop F1 1.0 (target 0.7), max BH-FDR q 0.049834 (target <= 0.1), out-of-sample checked yes, 294440 rows in `discovered_link` labelled `computed`.

## 3. Top 30 discovered findings (computed, with evidence)

1. **comovement** s:2dcb7223fe5fd6e8 -> s:c25cbd121305f9de · stat 0.8736 · q 0.0 · n 99 · window 2018-09-01 00:00:00..2026-11-01 00:00:00 · evidence s:2dcb7223fe5fd6e8, s:c25cbd121305f9de
2. **comovement** s:aed05a83a4824cca -> s:c25cbd121305f9de · stat 0.8488 · q 0.0 · n 99 · window 2018-09-01 00:00:00..2026-11-01 00:00:00 · evidence s:aed05a83a4824cca, s:c25cbd121305f9de
3. **comovement** s:0742ff8b5f82ee3b -> s:086850ce69b34c04 · stat 1.0 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:0742ff8b5f82ee3b, s:086850ce69b34c04
4. **comovement** s:adb60fd82be3df31 -> s:e6865ee87588ffa9 · stat 0.9994 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:adb60fd82be3df31, s:e6865ee87588ffa9
5. **comovement** s:e4f32bb6df421034 -> s:e6865ee87588ffa9 · stat 0.9984 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:e4f32bb6df421034, s:e6865ee87588ffa9
6. **comovement** s:718adef2d81786b0 -> s:811160203ce1f751 · stat 0.9979 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:718adef2d81786b0, s:811160203ce1f751
7. **comovement** s:615f4f19b061aeb2 -> s:7d653b7bb518aef6 · stat 0.9975 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:615f4f19b061aeb2, s:7d653b7bb518aef6
8. **comovement** s:718adef2d81786b0 -> s:7d653b7bb518aef6 · stat 0.9975 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:718adef2d81786b0, s:7d653b7bb518aef6
9. **comovement** s:a70127069df52283 -> s:b77384aa5728463c · stat 0.9975 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:a70127069df52283, s:b77384aa5728463c
10. **comovement** s:615f4f19b061aeb2 -> s:811160203ce1f751 · stat 0.9973 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:615f4f19b061aeb2, s:811160203ce1f751
11. **comovement** s:7123aed46ede2fff -> s:a70127069df52283 · stat 0.997 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:7123aed46ede2fff, s:a70127069df52283
12. **comovement** s:7d653b7bb518aef6 -> s:811160203ce1f751 · stat 0.997 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:7d653b7bb518aef6, s:811160203ce1f751
13. **comovement** s:615f4f19b061aeb2 -> s:718adef2d81786b0 · stat 0.9967 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:615f4f19b061aeb2, s:718adef2d81786b0
14. **comovement** s:7123aed46ede2fff -> s:811160203ce1f751 · stat 0.9964 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:7123aed46ede2fff, s:811160203ce1f751
15. **comovement** s:7123aed46ede2fff -> s:b77384aa5728463c · stat 0.9963 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:7123aed46ede2fff, s:b77384aa5728463c
16. **comovement** s:7d653b7bb518aef6 -> s:a70127069df52283 · stat 0.9963 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:7d653b7bb518aef6, s:a70127069df52283
17. **comovement** s:811160203ce1f751 -> s:a70127069df52283 · stat 0.9963 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:811160203ce1f751, s:a70127069df52283
18. **comovement** s:615f4f19b061aeb2 -> s:a70127069df52283 · stat 0.9961 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:615f4f19b061aeb2, s:a70127069df52283
19. **comovement** s:718adef2d81786b0 -> s:a70127069df52283 · stat 0.9961 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:718adef2d81786b0, s:a70127069df52283
20. **comovement** s:7123aed46ede2fff -> s:7d653b7bb518aef6 · stat 0.9959 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:7123aed46ede2fff, s:7d653b7bb518aef6
21. **comovement** s:7123aed46ede2fff -> s:718adef2d81786b0 · stat 0.9957 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:7123aed46ede2fff, s:718adef2d81786b0
22. **comovement** s:615f4f19b061aeb2 -> s:7123aed46ede2fff · stat 0.9955 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:615f4f19b061aeb2, s:7123aed46ede2fff
23. **comovement** s:811160203ce1f751 -> s:b77384aa5728463c · stat 0.9955 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:811160203ce1f751, s:b77384aa5728463c
24. **comovement** s:7d653b7bb518aef6 -> s:b77384aa5728463c · stat 0.9949 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:7d653b7bb518aef6, s:b77384aa5728463c
25. **comovement** s:615f4f19b061aeb2 -> s:b77384aa5728463c · stat 0.9946 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:615f4f19b061aeb2, s:b77384aa5728463c
26. **comovement** s:718adef2d81786b0 -> s:b77384aa5728463c · stat 0.9945 · q 0.0 · n 64 · window 2021-08-01 00:00:00..2026-11-01 00:00:00 · evidence s:718adef2d81786b0, s:b77384aa5728463c
27. **comovement** s:4acf4bf46a3a3144 -> s:ef1431032c585bba · stat 1.0 · q 0.0 · n 62 · window 2021-08-01 00:00:00..2026-10-01 00:00:00 · evidence s:4acf4bf46a3a3144, s:ef1431032c585bba
28. **comovement** s:10e6074cc16b0c41 -> s:82611396a410decc · stat 0.9407 · q 0.0 · n 70 · window 2021-02-01 00:00:00..2026-11-01 00:00:00 · evidence s:10e6074cc16b0c41, s:82611396a410decc
29. **comovement** s:f3046c20b1296c03 -> s:f33056eabdd905ac · stat 0.9343 · q 0.0 · n 70 · window 2021-02-01 00:00:00..2026-11-01 00:00:00 · evidence s:f3046c20b1296c03, s:f33056eabdd905ac
30. **comovement** s:3eb89b1e5b3c81fc -> s:f33056eabdd905ac · stat 0.9342 · q 0.0 · n 70 · window 2021-02-01 00:00:00..2026-11-01 00:00:00 · evidence s:3eb89b1e5b3c81fc, s:f33056eabdd905ac

## 4. Discovery questions (>= 3 hops)

- D-001 (lead_lag, hops 4): Between 2018-09-01 00:00:00 and 2026-11-01 00:00:00, did commodity_grains move 1 month(s) behind freight_dry? Quantify it, then find the documents that connect the two domains.
- D-002 (lead_lag, hops 4): Between 2021-08-01 00:00:00 and 2026-11-01 00:00:00, did asset_newbuild move 1 month(s) behind freight_dry? Quantify it, then find the documents that connect the two domains.
- D-003 (lead_lag, hops 4): Between 2018-09-01 00:00:00 and 2026-11-01 00:00:00, did commodity_grains move 2 month(s) behind commodity_iron_ore? Quantify it, then find the documents that connect the two domains.
- D-004 (lead_lag, hops 4): Between 2018-08-01 00:00:00 and 2026-11-01 00:00:00, did commodity_coal move 2 month(s) ahead of commodity_iron_ore? Quantify it, then find the documents that connect the two domains.
- D-005 (lead_lag, hops 4): Between 2021-07-01 00:00:00 and 2026-11-01 00:00:00, did bunkers move 0 month(s) behind commodity_coal? Quantify it, then find the documents that connect the two domains.
- D-006 (lead_lag, hops 4): Between 2021-07-01 00:00:00 and 2026-11-01 00:00:00, did asset_secondhand move 0 month(s) behind bunkers? Quantify it, then find the documents that connect the two domains.
- D-007 (lead_lag, hops 4): Between 2021-07-01 00:00:00 and 2026-11-01 00:00:00, did asset_secondhand move 2 month(s) ahead of freight_dry? Quantify it, then find the documents that connect the two domains.
- D-008 (lead_lag, hops 4): Between 2021-08-01 00:00:00 and 2026-11-01 00:00:00, did commodity_coal move 2 month(s) ahead of container? Quantify it, then find the documents that connect the two domains.
- D-009 (lead_lag, hops 4): Between 2018-09-01 00:00:00 and 2026-11-01 00:00:00, did commodity_iron_ore move 2 month(s) ahead of freight_dry? Quantify it, then find the documents that connect the two domains.
- D-010 (comovement, hops 3): How tightly did s:2dcb7223fe5fd6e8 and s:c25cbd121305f9de co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.
- D-011 (comovement, hops 3): How tightly did s:aed05a83a4824cca and s:c25cbd121305f9de co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.
- D-012 (comovement, hops 3): How tightly did s:0742ff8b5f82ee3b and s:086850ce69b34c04 co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.
- D-013 (comovement, hops 3): How tightly did s:adb60fd82be3df31 and s:e6865ee87588ffa9 co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.
- D-014 (comovement, hops 3): How tightly did s:e4f32bb6df421034 and s:e6865ee87588ffa9 co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.
- D-015 (comovement, hops 3): How tightly did s:718adef2d81786b0 and s:811160203ce1f751 co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.
- D-016 (comovement, hops 3): How tightly did s:615f4f19b061aeb2 and s:7d653b7bb518aef6 co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.
- D-017 (comovement, hops 3): How tightly did s:718adef2d81786b0 and s:7d653b7bb518aef6 co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.
- D-018 (comovement, hops 3): How tightly did s:a70127069df52283 and s:b77384aa5728463c co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.
- D-019 (comovement, hops 3): How tightly did s:615f4f19b061aeb2 and s:811160203ce1f751 co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.
- D-020 (comovement, hops 3): How tightly did s:7123aed46ede2fff and s:a70127069df52283 co-move, and which publishers reported both? Take the value from the data, then explain the mechanism with citations.

## 5. Honesty caveats (read before approving)

- The discovery multi-hop F1 of 1.0 is a **consistency check, not a capability claim**: the gold multi-hop components and the graded answer are recomputed by the same deterministic numeric-slot reader, so agreement mainly shows that reader is stable on authored text.
- The backtest spans 20 frozen dates, but the reported directional hit rate rests on a thin sample (`n` in `kb/state/p7/backtest.json`) and carries no confidence interval. It is reported because the frozen `analyst_backtest_hit_rate_reported` flag requires it, not as a track record.
- Two earlier `p7_eval --report` runs each spent real money and produced no artefact (Defects 51/52: a grader crash and a host DNS outage). Both loses are counted in the pipeline spend shown above; the eval numbers here come from one completed run.
- Defect 53 (fixed before the run above): the eval previously exercised only a single chunk `search`, so 240 of 250 items abstained. That made `refusal_gap_accuracy 1.0` an **artefact of an abstention storm**, not capability, and made `faithfulness 0.0` a vacuous zero (no evidence was ever recorded, so the judge was never called). Both numbers above now measure the contract: every claim is scored against cited evidence.
- `retrieval_recall_at_20` is a **doc-id surface**: it re-runs chunk `search` and checks whether the gold document appears in the top 20. A read-only probe shows that surface is capped at 45/95 doc-bearing gold items (0.4737) whatever the answer does, and 25 of those gold items carry an observation whose `doc_id` is NULL, so no chunk can ever rank for them. The frozen target was NOT lowered. The series-to-observation arm added under Defect 53 covers doc-less numeric gold — it is a **complement**, with zero reach on the multi-hop and SEC-section types by construction.
- `faithfulness` was graded on a sample: 43 judged, 17 ungraded because the judge host returned 429/503 or a malformed verdict. The ungraded items are excluded from the mean rather than scored as failures, so the figure is the mean over what could be judged, and it is reported with that count beside it.

## 6. Recommendation

- P7 gate: FAIL. Do not publish yet.
- Failing arms: exact_match_numeric 0.44 vs target 0.97; retrieval_recall_at_20 0.4842 vs target 0.85; multihop_f1 0.1044 vs target 0.75; faithfulness 0.5248 vs target 0.95. Passing arms: refusal_gap_accuracy 1.0.
- The frozen targets were not lowered and no gate was waived to reach this packet. `kb/gates.yaml` is unchanged (tripwire-enforced).
- C2 needs the owner's chat approval before P8 and the release; this file is the evaluation packet only (`kb/reports/C2_APPROVED.md` is written from the owner's message, never by the agent).
