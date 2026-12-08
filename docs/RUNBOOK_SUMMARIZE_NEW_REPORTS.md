# Runbook: summarise new reports (Broker Library)

**Trigger phrase.** The owner says something like *"summarise the new reports"*, *"summarise everything"*,
or *"do the monthly summaries"*. This file is the whole job. Any agent (Claude Code, Codex, ...) can do
it from a plain checkout of `main`.

**No API key, no Hugging Face login, no paid model access is needed.** You (the agent) and your
subagents read each report and write its summary. The script picks the work, checks every answer
hard, writes only the accepted ones into the Library and ships them to main.

## What already happens automatically (do not redo)

| When | Job | Result |
|---|---|---|
| Monday 06:00 UTC (often runs 3-6 h late) | `.github/workflows/kb_weekly_cloud.yml` | Ingests new reports. **Harvests** every written summary already on main into the KB cache (so your work survives), rebuilds the Library, gives each new issue a **keyless** summary (verbatim "key sentences", labelled *Key sentences, auto* on the site), commits `data/kb_site/library/*.json` to main. |
| Daily 07:45 UTC | `.github/workflows/intel_daily.yml` | Rebuilds `data/kb_site/library_pub/*.json` and `library_digest.json` (the Library pages and counts). |

**Your job** is the upgrade: replace keyless (or blank, or non-English) summaries with written ones,
for every report type: broker reports and SEC filings alike.

## The job

From the repo root:

```bash
git fetch origin && git checkout -B summaries/$(date +%F) origin/main

# 1. What is left (changes nothing)
python -X utf8 scripts/library/summarize_new.py status

# 2. Work packets: one JSON per report, grouped in batches of 20 (one batch per subagent)
python -X utf8 scripts/library/summarize_new.py export            # --no-sec = broker only, --limit N = try a few
```

3. **Write the answers.** Read `.work/summaries/INSTRUCTIONS.md` yourself first. Then give each
   batch folder `.work/summaries/packets/batch_NNN/` to one subagent, several in parallel. Use a
   capable model (the owner wants quality: Sonnet or better, not a small/fast model). Prompt each
   subagent with exactly this, filling in the batch:

   > Working dir: `<repo root>`. Read `.work/summaries/INSTRUCTIONS.md` fully, then write one answer
   > file per packet in `.work/summaries/packets/batch_NNN/` (save to
   > `.work/summaries/answers/<doc_id>.json`). Then run
   > `python -X utf8 scripts/library/summarize_new.py check` and fix any rejected answer of yours
   > until your answers pass. Do not touch other files, do not commit. Report: doc_ids written, check result.

   No subagents available? Do the batches yourself, one at a time, same rules.

```bash
# 4. Everything must pass. Fix each answer listed (reasons are in .work/summaries/rejects.json)
python -X utf8 scripts/library/summarize_new.py check

# 5. Write the accepted answers into the Library and rebuild the Library pages
python -X utf8 scripts/library/summarize_new.py import

# 6. Commit ONLY the Library files, open a PR, merge it, start the site rebuild
python -X utf8 scripts/library/summarize_new.py deploy
```

Big backlog (hundreds of reports)? Loop steps 2-5 in rounds of a few hundred; `export` skips reports
that already have an answer, and answers are kept between rounds. Deploy once at the end.

## Guards built into the script (do not work around them)

| Mistake an agent can make | What stops it |
|---|---|
| Invented, rounded or computed number in the summary | `check`: every number in `summary` must appear in the report, title or date |
| Quote that is paraphrased, not copied | `check`: every `quote` must be in the report verbatim (quotes, dashes, spaces normalised) |
| `key_numbers.value` unrelated to its quote | `check`: the value's number must be in its quote |
| Summary pasted from the report | `check`: rejects when half or more of its sentences are copied |
| Chinese / non-English, markdown, bullets, one-liners, essays | `check`: English prose, 2-5 sentences, 120-1200 characters |
| Answer for the wrong report, or for an old version of it | `check`: `doc_id` must equal the file name; `text_sha` must match the current text |
| Lazy `"skip"` on a real report | `check`: skip allowed only for cover pages (120 words of prose or fewer) |
| Bad segment or direction | `check`: fixed lists only |
| Importing with errors outstanding | `import` refuses while any answer is rejected (`--allow-rejects` imports only the good ones) |
| Overwriting a good written summary | `import` only fills issues without one (`--force` exists for a deliberate redo; do not use it otherwise) |
| Committing on `main`, or committing other files | `deploy` refuses on `main`, and refuses if anything outside `data/kb_site/library/` and `library_pub/` is modified |
| Changing anything but summaries in a shard | `deploy` diffs each shard against `origin/main` and refuses if any other field changed |
| Racing the weekly job | `deploy` refuses while `kb_weekly_cloud` is running or queued, and if main's Library changed since your branch started (redo on a fresh branch; answers are kept) |
| Monday's rebuild wiping your summaries | `kb_weekly_cloud` runs `library_summarize.py --harvest` before rebuilding the Library, and the merge never replaces a written summary with a keyless one |

Never edit `data/kb_site/library/*.json` by hand, never invent a summary for a report whose text is
missing (`export` leaves those out and says how many), and never use opinions or facts that are not
in the report itself.

## Verify (do not claim done without this)

1. `status` again: what is left should be only reports you skipped as cover pages (about 27 SEC
   filings) plus any you chose not to do.
2. After the merge and the intel build (about 15 minutes; `gh run list --workflow intel_daily.yml`):
   `curl -s https://yieldchaser.github.io/Shipping/data/kb_site/library_digest.json | python -c "import json,sys;print(json.load(sys.stdin)['totals'])"`
   `summarised` should be close to `reports`.
3. Open the site, Intelligence -> Library & Zones, open a publisher you summarised: the new issues
   show a written summary in English, no *Key sentences, auto* label.
4. Report to the owner: how many written (broker / SEC), how many skipped and why, PR link.

## Optional: an API model instead of subagents

If an OpenAI-compatible key happens to be available, `api-run` fills the answers from the packets
(same checks apply afterwards: run `check`, fix or delete rejects, then `import` and `deploy`):

```bash
LIB_API_KEY=... LIB_API_BASE=https://.../v1/chat/completions LIB_MODEL=... \
  python -X utf8 scripts/library/summarize_new.py api-run
```

On the owner's machine `LIB_KEYS=12,13,14,15` uses the AMD Token Lab keys from `~/.dsh/.credentials.yaml`
(about $0.001 per report). Not required: the subagent route above is the default.

## Where things live

| What | Where |
|---|---|
| This job's script | `scripts/library/summarize_new.py` |
| Work folder (git-ignored) | `.work/summaries/`: `INSTRUCTIONS.md`, `packets/`, `answers/`, `rejects.json` |
| Library shards (one per publisher) | `data/kb_site/library/*.json` (field `summary` per issue) |
| Library pages the site reads | `data/kb_site/library_pub/*.json`, `data/kb_site/library_digest.json` (built by `scripts/intel/library.py`) |
| Weekly harvest + keyless pass + merge | `.github/workflows/kb_weekly_cloud.yml`, step "Export site data"; code in `kb/library_summarize.py` (branch `kb-build`) |
| KB summary cache | Hugging Face `yieldchaser/shipping-kb`, `current/kb/state/_library/summaries.bundle.tar*` (the weekly job maintains it; you do not touch it) |
| Site rendering | `assets/intel/intel_library.js` |

## Troubleshooting

- **`check` keeps rejecting a number**: write it exactly as the report does (`122,087,500`, not
  `122.1 million`), or leave it out of the summary.
- **`text_sha does not match`**: the report text changed since export; run `export` again and redo that one.
- **`deploy` refused, main changed the Library**: `git checkout -B summaries/$(date +%F) origin/main`,
  then `import` and `deploy` again. Answers in `.work/` are kept.
- **`gh` not installed**: `deploy` pushes the branch and says so; open and merge the PR on GitHub, then
  run the `intel_daily` workflow with `skip_scoring=true`.
- **Summaries vanished after a Monday run**: should not happen (harvest). If it does, the answers are
  still in `.work/summaries/answers/`: fresh branch, `import`, `deploy`, and report it to the owner.
