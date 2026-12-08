# KB Cloud Weekly (KB to website, no laptop)

The weekly knowledge-base refresh and the Research-tab data export run in GitHub Actions. The laptop is not involved.

Broker Library summaries: this job gives new reports a keyless "key sentences" summary, after first harvesting
the written summaries already on main into the cache (so they survive the rebuild). Written summaries are an
owner-triggered agent job, no API key needed: see [`RUNBOOK_SUMMARIZE_NEW_REPORTS.md`](RUNBOOK_SUMMARIZE_NEW_REPORTS.md).

## How it works

Workflow: `.github/workflows/kb_weekly_cloud.yml` (Monday 06:00 UTC, or Run workflow manually). One run at a time (`concurrency: kb-weekly-cloud`).

1. Free runner disk, check out `main`, install Python 3.12 and the dependencies (`duckdb==1.5.6` is pinned to the version that wrote the KB file).
2. Overlay the KB code from the `kb-build` branch into the workspace (`git archive origin/kb-build kb | tar -x`). `main` does not hold `kb/*.py`; the overlay is never staged or committed.
3. Pull the KB pack from the private Hugging Face dataset and unpack it (`kb.cloud.hf_store pull`, `kb.cloud.unpack --delete-parts`). Every part's sha256 is verified.
4. `kb.ingest_weekly --since <today - 14d> --extractor rules`, then `--repair-journal-since <run start>`, then (only if the embedding secret exists) `--vec-append` (old index, skips) and `python -m kb.vec_v35_append` (live index), then `--fts`, then `--p6`.
5. `kb.site_export --all` and `kb.desk_facts`.
6. Commit only `data/kb_site/**` to `main` through `scripts/ci/rebase_push.sh` (owned path `^data/kb_site/`; the step fails if anything else is staged).
7. Checkpoint `ledger.sqlite`, pack the new KB (`kb.cloud.pack`) and push it to the dataset (`kb.cloud.hf_store push`).

DuckDB limits are set in the KB code itself (`memory_limit` 1 GB, `threads` 2 in `ingest_weekly` and `site_export`, at most 3 GB overall).

The KB holds book and broker-report text. It exists only in the private dataset and on the runner; it is never committed to this repository.

## Storage layout

Dataset `yieldchaser/shipping-kb` (private; override with the repository variable or env `KB_HF_REPO`). `current/` holds `manifest.json` plus zstd parts (one stream per at most 1.8 GB of source, so every part is under 1.9 GB). Packed: `kb/state/kb.duckdb`, `ledger.sqlite`, `vec/`, `vec_v35/` (only when its `meta.json` has `complete: true`), `p6/`, `p5/`, `p4c/`, `desk/`, `_library/` (per-doc library summaries). `manifest.json` lists each file and part with sha256, bytes, part number, plus `kb_through` and `created_utc`.

Local commands (token only from the `HF_TOKEN` environment variable):

```
python -m kb.cloud.pack --out <dir> [--kb-through YYYY-MM-DD]
python -m kb.cloud.hf_store push --pack-dir <dir> --dry-run     # list what would upload
python -m kb.cloud.hf_store push --pack-dir <dir>
python -m kb.cloud.hf_store pull --dest <dir> [--revision <tag>]
python -m kb.cloud.hf_store tags
python -m kb.cloud.unpack --src <dir>/current --root <repo root> [--verify-only]
```

First upload: stop every process that has `kb/state/kb.duckdb` or `ledger.sqlite` open (a live SQLite WAL is not packed), pack, dry-run, then push.

## Secrets and variables

| Name | Needed | Used for |
| --- | --- | --- |
| `HF_TOKEN` (secret) | yes | pull and push of the dataset (write access) |
| `NVIDIA_API_KEY` (secret; falls back to the existing `NIM_API_KEY`) | optional | embeddings. The workflow writes `~/.dsh/.credentials.yaml` (`refs.NVIDIA_API_KEY`) from it. `--vec-append` targets the old `vec/` index (`nemotron-3-embed-1b`, retired: NIM 410 since 2026-11-23) and skips with exit 0; `kb.vec_v35_append` embeds new chunks into `vec_v35/` (`nemotron-3.5-embed-1b`, `input_type=passage`) and links `chunk.vec_row`. Retrieval (`kb/retrieve_hybrid.resolve_vec_dir`) uses `vec_v35/` once it is complete and aligned. Without either secret the step is skipped. |
| `KB_HF_REPO`, `KB_CODE_REF`, `KB_EXTRACTOR` (repository variables) | no | dataset id, KB code branch (default `kb-build`), extraction provider (default `rules`) |

If `KB_EXTRACTOR` is set to `llm` or `auto`, the LLM key secrets that W16's extractor needs must be added as well (they are not wired in by default).

## Dependency on W16

The workflow passes `--extractor rules|llm|auto` to `kb.ingest_weekly`. That flag and `kb/extract_rules/` come from W16 and must be on `kb-build` first; the workflow fails early with a clear message if the flag is missing. With `rules`, the workflow adds `--no-pin` (no AMD keys needed).

## Rollback

Before each push the previous head is tagged `prev-<UTC stamp>` (last 3 kept); the new head is tagged `pack-<UTC stamp>`. To roll back a bad pack:

```
python -m kb.cloud.hf_store tags
python -m kb.cloud.hf_store pull --dest kbpack --revision prev-20261201T060000Z
python -m kb.cloud.hf_store push --pack-dir kbpack/current       # makes that pack current again
```

Site data is rolled back with a normal `git revert` of the `kb: weekly cloud refresh` commit. A failed run before step 6 changes nothing; a failure after step 6 but before 7 only leaves the site ahead of the stored KB, and the next run re-ingests the same 14-day window.

## Cost and limits

- GitHub Actions: standard runner, free for public repos; the job has a 345 minute timeout. Disk is the tight resource (about 14 GB free, more after the cleanup step): unpacked KB is roughly 8 GB, so parts are deleted as they are unpacked.
- Hugging Face: private dataset storage; the KB pack plus up to 3 previous revisions. Check the account's private storage quota.
- Embeddings use the free NVIDIA NIM tier; a very large backlog may need several runs.
- Scheduled GitHub crons often start 3 to 6 hours late.
- Not included: sentiment run_weekly and desk question answering (LLM). Only `kb.desk_facts` runs.

## Daily Signal Ocean fleet sync (stays local)

The Signal Ocean sync keeps running from the local Windows task `\ShippingFleetSync` (`scripts/acquire/run_scheduled_fleet_sync.py`, daily 10:00 IST).
It depends on the logged-in browser session stored on the laptop, which a GitHub runner cannot reuse reliably, so the owner chose to keep it local (2026-12-06).
A draft cloud workflow exists outside the repo (`kb_orchestrator/drafts/fleet_sync_daily.yml`) if this is revisited; it would need `SIGNAL_EMAIL` / `SIGNAL_PASSWORD` secrets.
