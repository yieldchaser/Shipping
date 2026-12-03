# P7 eval — §12 gold-set scoring

- items: 250 · wall: 14022.6 s · spend: $2.3204 (judge $0.0015)
- model: `DeepSeek-V4.1-Flash` · judge: `Gemma-4-31B-IT` · judged: 43 graded · 17 UNGRADED
- result: FAIL

| metric | value | target | pass |
|---|---|---|---|
| exact_match_numeric | 0.44 | 0.97 | NO |
| retrieval_recall_at_20 | 0.4842 | 0.85 | NO |
| multihop_f1 | 0.1044 | 0.75 | NO |
| refusal_gap_accuracy | 1.0 | 0.95 | yes |
| faithfulness | 0.5248 | 0.95 | NO |

## Graded counts

- gold questions: 250 (frozen `qa_gold_questions` target 250) — PASS
- items: 250
- exact_graded: 125
- recall_graded: 95
- refusal_graded: 40
- multihop_graded: 35
- faithfulness_graded: 43
- faithfulness_ungraded: 17

## Judge outages (ungraded, not scored)

- HTTPError: HTTP Error 429: Too Many Requests
- HTTPError: HTTP Error 503: Service Temporarily Unavailable
- bad_score:missing 'supported'

## Deviations

- D16: exact match compares gold numbers (tolerance aware) against numbers in the answer.
- D17: faithfulness is judged by a model from another family than the extractor (`Gemma-4-31B-IT`, fallback `Qwen3.8-27B`);
  measured cross-family check: `judge_family_differs = n/a` (judge family `gemma` vs writer family `deepseek`);
  the judged sample is seeded and reproducible.
- D40: every §12 target in this table is read from the frozen `kb/gates.yaml`; an unreadable one shows `n/a` and cannot pass.
