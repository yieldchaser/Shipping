# W3 — Real incremental KB ingest

Date: 2026-12-04 · Branch: kb-build · Phase: W3

## What shipped

The KB now has a real apply path — new broker reports flow into the GraphRAG
automatically, no manual rebuild.

| File | Role |
|---|---|
| `kb/ingest_weekly.py` | per-doc incremental driver (new) |
| `kb/update.py` | `--apply/--since/--db/--skip-extract/--limit` wired to driver |
| `kb/tests/test_w3_ingest.py` | 9 unit tests, all passing |
| `kb/run_weekly_local.ps1` | weekly wrapper (ingest → site_export → sentiment) |
| `kb/state/_w3_amd_probe.py` | one-shot AMD key 6/7 reachability probe |

## Pipeline per doc

document → section → chunk (norm_sha dedup) → tag (Aho-Corasick) →
pack (≤6 chunks, ≤3500 tok) → LLM extract (DeepSeek-V4-Flash, keys 6/7) →
p5 gate (verbatim quote + number-in-quote) → p5 per-chunk DELETE/INSERT.

Journaled + resumable: `ingest_journal(doc_id, status, ingested_at, error, chunks,
claims, events, edges)`. `journal_done()` skips already-ok docs on re-run; a failed
doc is retried, never silently dropped.

## Verified (execution)

- `detect_new(since=2026-11-07)` on `_t6` dev copy: **227 pending docs**
  (Fearnleys 42 · Breakwave 37 · SMM 19 · Baltic 15 · Drewry 15 · others).
- Smoke: `update --apply --db kb/state/_t6/kb.duckdb --since 2026-11-07 --limit 1
  --skip-extract` → PASS: Affinity doc, 8 chunks, 4 extract_chunks, journal row
  `8ab001b4c85c19de ok`.
- Unit tests: `python -m pytest kb/tests/test_w3_ingest.py -q` → 9 passed
  (detect scope/dedup, chunk rows, norm_sha dedup, pack bounds, journal idempotency,
  skip-extract, p5 insert path, unresolved-entity drop).

## BLOCKED — real extraction catch-up

The LLM extraction of the 227 pending docs cannot run yet.

- `events.log`: `2026-12-04 22:50 PAUSED by lead: AMD account blocked for non-course
  use. All AMD workers stopped.`
- Probe `kb/state/_w3_amd_probe.py` re-confirms **401 `Invalid Token Lab API key`**
  on keys 6 and 7 against api.tokenlab.amd.com.
- Owner-level decision; not a rate limit or code bug. The `--skip-extract` path
  (document/section/chunk/tag) is proven working; only the LLM leg is gated.

## Resume the catch-up when AMD returns

```powershell
# dev copy first (full run, extract on)
python -m kb.update --apply --db kb/state/_t6/kb.duckdb --since 2026-11-07

# then the live KB, weekly
python -m kb.update --apply --since (Get-Date).AddDays(-14).ToString('yyyy-MM-dd')
```

The run is journaled: re-invoking after an interruption continues where it stopped,
never re-ingesting ok docs.

## Weekly automation (manual)

`kb/run_weekly_local.ps1` runs ingest → site_export --all → sentiment run_weekly,
logging to `kb/logs/weekly_*.log` and ending with a `WEEKLY OK` marker. Register
with Task Scheduler manually (example `schtasks /Create` in the file header); the
script does NOT self-register.

## Cost guard

`kb/update.py --dry-run` (P8 gate) still prices a 14-day window from the ledger and
fails closed on unmeasured families. The `--apply` path spends only on new/changed
docs; embeddings/FTS/vec append are incremental.
