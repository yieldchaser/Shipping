# Runbook: summarise new broker reports (Broker Library)

**Trigger phrase.** The owner says something like *"summarise the new reports"*, *"summarise everything"*,
or *"do the monthly summaries"*. This file is the whole job. Any agent (Claude Code, Antigravity, Codex, ...)
can do it from a plain checkout of `main`.

## What already happens automatically (do not redo)

| When | Job | Result |
|---|---|---|
| Monday 06:00 UTC | `.github/workflows/kb_weekly_cloud.yml` | New reports are ingested into the KB on Hugging Face, every new Library issue gets a **keyless** summary (verbatim "key sentences", no AI model, labelled *Key sentences, auto* on the site), summaries are merged into `data/kb_site/library/*.json` and committed to main. |
| Daily 07:45 UTC | `.github/workflows/intel_daily.yml` | Rebuilds the Intelligence tab, including `data/kb_site/library_pub/*.json` and `library_digest.json` (the Library pages and counts). |

So the site never shows a blank card. **Your job** is the upgrade: replace keyless (and any blank or
non-English) summaries with **written LLM summaries**, and make sure the weekly job keeps them.

## The job (about 10 minutes of work; the model run takes longer)

From the repo root, on a branch off the latest `main`:

```bash
git fetch origin && git checkout -B summaries/$(date +%F) origin/main
pip install duckdb pyyaml zstandard huggingface_hub pandas pyarrow   # once

# 1. See what is left (pulls the summary cache from Hugging Face; changes nothing in the repo)
python -X utf8 scripts/library/summarize_new.py status

# 2. Summarise. Broker reports first; add SEC filings when there is budget.
LIB_KEYS=12,13,14,15 python -X utf8 scripts/library/summarize_new.py run --no-sec
LIB_KEYS=12,13,14,15 python -X utf8 scripts/library/summarize_new.py run          # everything, SEC included

# 3. Commit only the Library data, open a PR, merge it
git add data/kb_site/library data/kb_site/library_pub
git commit -m "data(library): LLM summaries for new reports $(date +%F)"
git push -u origin HEAD
gh pr create --base main --fill && gh pr merge --squash

# 4. Rebuild the Library counts now instead of waiting for tomorrow's daily build
gh workflow run intel_daily.yml -f skip_scoring=true
```

`run` does, in order: overlays the KB code from `origin/kb-build` (as CI does) -> pulls the summary
cache bundle from Hugging Face -> summarises every Library issue without a written summary from its
report text (the issue's `path`, a markdown file in this repo) -> attaches the summaries to
`data/kb_site/library/*.json` and rebuilds `data/kb_site/library_pub/` -> **pushes the cache bundle back
to Hugging Face**. That last step is what stops next Monday's cloud merge from overwriting the new
summaries with keyless ones. Do not skip it (`--no-push` is for tests only).

Useful flags: `--dry-run` (list what it would summarise), `--limit N` (try a few first),
`--workers N` (default 4 parallel calls), `--no-sec` (broker reports only).

## Verify (do not claim done without this)

1. `status` again: the broker count left should be 0 (or only the reports that failed, listed in the run log).
2. After the PR merge and the intel build finish (about 15 minutes):
   `curl -s https://yieldchaser.github.io/Shipping/data/kb_site/library_digest.json | python -c "import json,sys;print(json.load(sys.stdin)['totals'])"`
   `summarised` should be close to `reports`. The ~27 that never get one are SEC filings that are only a cover page.
3. Open the site, Intelligence -> Library & Zones, open a publisher: new issues show a written summary
   (no *Key sentences, auto* label) in English.

## Model access

The script talks to any OpenAI-compatible chat API. First match wins:

| Set | Meaning |
|---|---|
| `LIB_API_KEY=...` (+ `LIB_API_BASE=https://.../v1/chat/completions`, `LIB_MODEL=...`) | any provider |
| `LIB_KEYS=12,13,14,15` | AMD Token Lab keys `AMD_TOKENLAB_API_KEY_12..15`, read from `~/.dsh/.credentials.yaml` (owner's machine). Which keys still have balance: `~/Downloads/AMD_TokenLab_keys.md`. |

Default model: `DeepSeek-V4-Flash` (the reference the prompts were tuned on). Use a good model; the
owner asked for quality over cost. Cost on Token Lab is about **$0.001 per report** (Dec 2026: 425
reports for $0.34); throughput about 10 reports a minute with 4 keys. The run stops by itself when a
key's remaining budget falls under $0.50; finished work is kept, rerun with another key.

Hugging Face: `HF_TOKEN` in the environment, or a cached `hf auth login` (owner's machine has one).
Dataset: `yieldchaser/shipping-kb` (private), file `current/kb/state/_library/summaries.bundle.tar*`.

## Rules the summaries follow (enforced by code, do not loosen)

- Every quote in `key_numbers` and `market_calls` must appear **verbatim** in the report text, or it is dropped.
- Summary and flag in **English**; a Chinese reply to an English report is discarded and retried next run.
- A blank reply is not cached (it would hide the report as "done").
- Never invent a summary for a report whose text is missing; it stays on the keyless fallback.

## Where things live

| What | Where |
|---|---|
| This job's script | `scripts/library/summarize_new.py` (main) |
| Prompts, validation, keyless extractor | `kb/library_summarize.py`, `kb/library_llm.py` (branch `kb-build`) |
| Weekly keyless pass + merge | `.github/workflows/kb_weekly_cloud.yml`, step "Export site data" |
| Library shards (one per publisher) | `data/kb_site/library/*.json` (field `summary` per issue) |
| Library pages the site reads | `data/kb_site/library_pub/*.json`, `data/kb_site/library_digest.json` (built by `scripts/intel/library.py`) |
| Summary cache (source of truth) | Hugging Face bundle above; local copy in `~/.shipping_kb/library_summaries` (`LIB_CACHE`) |
| Site rendering | `assets/intel/intel_library.js` |

## Troubleshooting

- **`HF_TOKEN is not set` / 401 from Hugging Face**: log in (`hf auth login`) or export `HF_TOKEN`.
- **`no live key among [...]`**: the key names in `LIB_KEYS` are not in `~/.dsh/.credentials.yaml`; use `LIB_API_KEY` instead.
- **HTTP 429 with budget 0, or 401**: that Token Lab key is out of points or revoked; try another.
- **Monday's cloud run put keyless summaries back**: the cache push (step 4 of `run`) was skipped or failed; rerun `run` (it re-pushes).
- **A report shows grey or odd text in the Library**: it has no summary yet; `status` lists it.
