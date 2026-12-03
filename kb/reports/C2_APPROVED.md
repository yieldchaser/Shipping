# C2 checkpoint — owner reply (verbatim)

checkpoint: C2
received: 2026-12-04
phase_at_approval: P7 (eval gate FAIL recorded in `kb/reports/C2_EVAL.md`; no gate lowered)
owner_message:
Approved C2 with the documented P7 Q&A deviations. Proceed to P8.

# Decision applied

- **C2 APPROVED by the owner's chat message above.** Per `docs/GRAPHRAG_AGENT_TASK.md:182` only the
  owner's chat message approves a checkpoint; this file records it verbatim and is written *after*
  the message, never before.
- The approval is **explicitly conditional on the documented deviations**: the P7 Q&A gate arms that
  failed have been reported honestly in `kb/reports/C2_EVAL.md` §5/§6 and in `kb/reports/STATUS.md`,
  with the frozen targets left untouched. The owner accepted that recorded state rather than
  requiring the arms to be met.
- **No gate was lowered, waived, or edited to earn this approval.** `kb/gates.yaml` is byte-identical
  to `origin/main` (tripwire-enforced). The four failing arms stand at their measured values:
  `exact_match_numeric 0.44` vs `0.97`, `retrieval_recall_at_20 0.4842` vs `0.85`,
  `multihop_f1 0.1044` vs `0.75`, `faithfulness 0.5248` vs `0.95`; `refusal_gap_accuracy 1.0` vs
  `0.95` passed. The deviations are: the D24 chunk-search recall ceiling, the D25 judge-call
  abstention-storm correction, the 43-judged/17-ungraded faithfulness denominator, and Defect 53's
  complement (not replacement) retrieval arm.
- **Authorization scope:** P8 only — the `kb-snapshot-<date>` GitHub Release with book rows removed,
  and `python -m kb.ask` verified working on the laptop (`docs/GRAPHRAG_AGENT_TASK.md:244`).
- The owner's standing rulings remain in force and are not superseded by this approval: the pipeline
  cap of $95.00 (frozen `kb/gates.yaml` records $82), `glm-5.3` escalation, no fifth paid P7 eval run
  without fresh owner direction, and inputs under `corpus/`, `data/`, `scripts/` stay read-only.
