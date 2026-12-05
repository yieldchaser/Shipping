# KB → website delivery, 2026-12-06

What shipped in PR #60, how it was verified, and what to watch. The Knowledge Base text itself never enters this
public repository; it lives in the private Hugging Face dataset and only derived, sourced numbers are published under
`data/kb_site/`.
## Overnight completion (2026-12-05 22:45 → 2026-12-06 07:00)

### Delivered and verified by execution

| Area | Result |
|---|---|
| KB catch-up | November documents ingested and repaired, then swapped live at 02:06 (old KB kept as `kb_prev_20261205.duckdb`). Live KB: **20,941 docs, 321,014 chunks, 79,842 claims, 81,085 events, 1986–2026, KB through 2026-12-03**. |
| Extraction bug (critical) | In json_object mode DeepSeek returned a flat `records` list, which parsed as empty. Every November ingest had inserted 0 claims. Fixed with a normaliser and per-item salvage; 205/266 cached answers became usable. The repair pass added 461 claims, 676 events and 257 edges at $0.12. Two self-duplicate and duplicate-PK crashes were also fixed. |
| W11 analyst Ask | Retrieval: multi-query BM25 + dense + graph + layers, RRF fusion, listwise rerank. 12/12 tests; 40-question eval mean **0.98** for $0.10. |
| W14 dense index | `vec_v35` (nemotron-3.5-embed-1b) holds 220,150 rows, plus **2,062 November texts appended**; every chunk is linked. Retrieval auto-selects it. Dense recall@20 **0.67 (18/27)**; the old index scores 0 because its model is retired (NIM 410). 494 rows (0.2%) could not be embedded. |
| W15 cloud weekly | `kb_weekly_cloud.yml` runs every Monday in GitHub Actions: pull KB from the private HF dataset → ingest (`--extractor rules`) → repair → v35 append → FTS → P6 → library → site export → commit `data/kb_site` → pack → push to HF. SignalOcean fleet sync **stays local** (owner decision). |
| W16 rule extraction | `kb/extract_rules/` (34 files), 19 tests. Observation recall is about 0.99 on text-supported gold. Precision is 0.23 over all rows and 0.71 on gold-covered tables; the extra rows are mostly real table numbers that the CSV gold never covered. `fab = 0`: every number is asserted verbatim. Rule observations are skipped for publishers whose CI series already exist (`ci_covers`), so nothing is duplicated. |
| Library | Summaries run on **Enclave** (deepseek-v4-flash): 3,298 merged by 02:21, then a 2025 pass overnight (see 7.3). `library/now.json` is rebuilt from the swapped KB (KB through 12-03, 97 docs in the last 14 days). |
| Desk (41 questions) | Rebuilt on the swapped KB. **0 deterministic hallucinations**, judge mean **9.49/10**, 34 ok / 7 partial (honest statuses kept). The old "LNG most bullish" error is gone: the answer is Capesize, 16 up / 7 down / 2 flat. Citations are now on-topic; 22 answers had cited an unrelated 2019 Aframax case study. |
| W17 site audit + fixes | Fixed: Leaflet NaN guard, ghost-ship overflow at 390px, KB stats strip, sentiment empty states, timeline grouped by year, duplicate timeline cite labels, sentiment gauges now show statement counts and flag thin weeks (Gas W49 = 3 statements). Final browser sweep of all 12 tabs: **0 NaN / undefined / "Not built yet", 0 console errors, no page overflow at 390px**. |

### Caveats

1. **Live Ask after AMD Token Lab expiry (Dec 14).** The site's QA panel uses user-supplied keys. A server-side Ask needs the Enclave router for answering and NVIDIA NIM for query embeddings. Queries must be embedded with nemotron-3.5 to match `vec_v35`.
2. **The weekly cloud job does not rebuild desk answers or sentiment.** Desk answers need an LLM, and sentiment needs the local units parquet. Desk facts refresh weekly; the answers stay as of 2026-12-05 until `kb.desk_questions` is rerun with a key.
3. **Drewry AIS is still RED.** Its source has published no new files since W43. This is a genuine pause.
4. The VLCC TCE outliers (~280k–1.1M USD/day) match the source CSVs. They are flagged, not altered.
5. W16 precision on non-CSV tables is unproven. While the AMD keys work, keep `--extractor auto`; `rules` is the post-expiry fallback.

### Operating notes

- **Weekly refresh:** `.github/workflows/kb_weekly_cloud.yml` (Mondays 06:00 UTC, or Actions → Run workflow; use
  `dry_run=true` to test without committing or pushing the KB). Needs `HF_TOKEN`; embeddings use `NVIDIA_API_KEY` or `NIM_API_KEY`.
- **Local fallback:** `kb/run_weekly_local.ps1` on the `kb-build` branch (same steps on the laptop; SignalOcean fleet sync runs only locally).
- **Desk answers:** `python -m kb.desk_facts && python -m kb.desk_questions --force && python -m kb.desk_judge`
  (needs an LLM key); `python -m kb.desk_questions --rederive` refreshes key numbers and citations without an LLM.
