# Ingest Pipeline — End to End

How a fresh publisher issue travels from the upstream site to a joined series on the site, which
workflow owns each stage, and how CI proves the whole chain is not silently broken.

The audit answer for any given day lives in two generated files, not in this document:

- `data/audit/e2e_freshness.json` — the per-publisher red/green panel (this doc explains it).
- `docs/CORPUS_CADENCE_AND_AUDIT.md` — the master cadence matrix (32 sources, latest dates, status).

Both are regenerated on every ingest run; numbers below are illustrative, read the files for today's.

---

## 1. The six stages

A publisher's issue is useful only if it survives every stage. The e2e audit checks the first four
(`fetched`, `parsed`, `tables`, `series`); the last two (`KB`, `site`) are downstream consumers.

| stage | what it means | where it lives | gate |
|---|---|---|---|
| **fetched** | the raw issue (PDF/HTML) or data file is downloaded and dated | `corpus/<nn>-<publisher>/` | `e2e_freshness.py` (fetched): newest raw date vs. the publisher's cadence |
| **parsed** | the raw issue is converted to Markdown | `data/extracted/md/<publisher>/` | `e2e_freshness.py` (parsed): newest MD on disk vs. the newest raw issue |
| **tables** | the recurring tables are extracted from the MD | `data/extracted/md/<publisher>/*.tables.json` (some gitignored) | `e2e_freshness.py` (tables): the newest MD contains its expected table |
| **series** | parsed rows are joined into the publisher's long-run series CSV | `data/extracted/series/` | `series_freshness.py` + `e2e_freshness.py` (series) |
| **KB** | the issue's chunks/claims/observations enter the knowledge graph | `kb/state/kb.duckdb` | `process_knowledge.yml` (frozen snapshot — see §5) |
| **site** | the cards/charts that read the series show the new value | `index.html` + `data/views/` | site export / freshness panels |

---

## 2. Which workflow owns which stage

Each workflow is a self-contained lane: fetch → parse → join → (commit). The paths it commits are
the files it owns; shared regenerated files are reconciled by `scripts/ci/rebase_push.sh`.

| workflow | publisher lane | stages |
|---|---|---|
| `broker_reports_weekly.yml` | multi-broker ingest (Advanced, Intermodal, Agora, Banchero, Lion, SSY, ISM…) | fetched → parsed → tables → series |
| `report_ingest.yml` | Clarksons, GMS, Best Oasis (Hellenic demolition/shipbuilding channels) | fetched → parsed → tables → series |
| `fearnleys_weekly.yml` | Fearnleys TC, Fearnpulse depth, dry-bulk growth | fetched → parsed → series |
| `poten_drewry_weekly.yml` | Poten, Drewry WCI/opinions, **Drewry AIS** | fetched → parsed → series |
| `signal_reports_weekly.yml` | Signal Ocean | fetched → parsed → series |
| `offshore_seabrokers_monthly.yml` | Seabrokers (Seabreeze) | fetched → parsed → series |
| `usda_weekly.yml` | USDA FAS + FGIS grain inspections | fetched → stored CSV |
| `upstream_commodity_flows.yml` | commodity flows (Brazil, Indonesia, Guinea, PPA…) | fetched → stored CSV |
| `daily_update.yml` | indices, flows, bunkers, **e2e audit + provenance** | derived caches only |
| `scheduled_pipeline_sync.yml` | cargo/congestion/geospatial derived caches | derived caches only |
| `process_knowledge.yml` | knowledge graph build (`kb.duckdb`) | parsed → KB |
| `scraper_smoke_test.yml` | live endpoint contracts (weekly, Wed 04:00 UTC) | fetched (network) |

---

## 3. `scripts/verify/e2e_freshness.py` — the panel

Composes two already-tuned gates rather than re-deriving thresholds:

- **fetched / parsed** reuse `scripts/audit/registry_facts.collect()` — the same logic behind
  `docs/CORPUS_CADENCE_AND_AUDIT.md` — so the panel and the cadence doc always agree.
- **series** reuses `scripts/verify/series_freshness.py` verbatim (its `SOURCES` series→publisher
  map, `CLOSED`, `OCCASIONAL`, and the `MD_NAME_FILTER` alternate-edition rules). A series mapped to
  no publisher is an external commodity join, covered by `check_data_freshness.py` instead.
- **tables** is the one new check: the newest MD must contain a markdown pipe table when the
  publisher is a *tables source* (≥80% of its recent MDs print tables). Text-only feeds
  (Baltic, Breakwave, Drewry opinions, Signal, SEC filings, Fearnleys Broker Voice, ISM, books)
  are not tables-gated.

### Design decisions that keep it honest

- **`parsed` globs the MD dir directly, not the registry's source-split.** The registry splits a
  shared MD dir by each MD's `source_file:` prefix; a Clarksons issue downloaded via the Hellenic
  shipbuilding channel is attributed to that (superseded) entry, which would make `broker_clarksons`
  look PARSE BEHIND while its MD sits right there on disk. Globbing settles it.
- **`tables` reads MD text, not `.tables.json` presence.** `data/extracted/md/hellenic/**/*.tables.json`
  is gitignored, so a fresh CI checkout never has VesselsValue sidecars — a sidecar-based gate would
  false-red it every run. Whether the rendered MD *contains* a table is the CI-stable signal.
- **Sources with no parse stage are exempt.** `series_date_csv` feeds (PPA), `Static / Reference`
  material (books), and `superseded_by` channels (Hellenic shipbuilding) have no MD to parse; the
  fetched stage uses `latest_series_date` for series-only feeds.

### Output and exit code

- Writes `data/audit/e2e_freshness.json`: `{generated, red_publishers, publishers:[{publisher,
  category_id, frequency, status, stages:{fetched,parsed,tables,series}, overall}]}`.
- Prints a one-line-per-publisher panel.
- **Exits 1** when any publisher's chain is RED (`--json-only` never fails — the CI wiring uses it,
  see §4). A RED row is a fix lane: the panel names the broken stage and the two dates that disagree.

Run locally:

```bash
python scripts/verify/e2e_freshness.py            # panel, exit 1 on any RED
python scripts/verify/e2e_freshness.py --json-only   # write JSON, exit 0
```

> `collect()` walks the whole corpus (~3 min, 59k files). This is why the audit runs once per day,
> not per lane.

---

## 4. CI wiring

`daily_update.yml` wires the audit as two steps with different jobs — report, then gate:

```yaml
- name: End-to-end ingest freshness audit          # after build_provenance_manifest.py
  if: "!cancelled()"
  continue-on-error: true
  run: |
    python scripts/verify/e2e_freshness.py --json-only     # writes data/audit/e2e_freshness.json
    ... emits ::warning naming the red publishers ...

- name: Commit and push changes                    # data/audit/e2e_freshness.json is committed here

- name: End-to-end pipeline freshness gate         # AFTER the commit
  if: always()
  run: ... reads the JSON, emits ::error and exits 1 on any RED ...
```

- The **audit** step runs `--json-only` (never fails) so the panel is always written, then emits a
  `::warning` naming the red publishers. `data/audit/e2e_freshness.json` is in the this workflow's
  commit block, so the panel ships with each daily run, and the Research tab's "Pipeline health"
  footer reads it.
- The **gate** step hard-fails the run when any publisher is RED. It runs **after** the commit so the
  day's indices/flows/bunker data still lands, and it re-reads the JSON the audit step wrote rather
  than walking the 59k-file corpus a second time (~3 min each). It degrades to a `::warning` if the
  JSON is absent, so an audit-step crash can never masquerade as a green gate.

The split is deliberate: the run is **red** (a fix lane is required) but the data is **not blocked**.

---

## 5. Stage gates outside the panel

- **Series join** — `scripts/verify/series_freshness.py` runs in `broker_reports_weekly.yml` as a
  `::warning` (the lane that stacks the most series). It fails when a live series lags its
  publisher's newest parsed issue beyond the cadence; closed/occasional series are listed with a
  reason, not failed. The daily `e2e_freshness.py` reuses the same logic to cover every publisher.
- **Commodity/cargo data** — `scripts/verify/check_data_freshness.py` (per-file lag table;
  `--create-issue` opens/updates a consolidated GitHub issue).
- **Live endpoint contracts** — `scripts/verify/smoke_test_scrapers.py` (20 live-network tests,
  `--target all|<name>`), run weekly by `scraper_smoke_test.yml` and on demand. Catches an upstream
  schema/endpoint change (e.g. a Socrata dataset raising before its rows appear).
- **Knowledge graph** — `process_knowledge.yml`. The KB is a **frozen snapshot**: it is rebuilt in
  bulk and lags the corpus by design, so it is reported but not gating in the e2e panel.
- **Provenance** — `scripts/verify/build_provenance_manifest.py` records row counts and date spans of
  the series appended each run (`data/provenance/manifest.json`).

---

## 6. When the panel goes RED

Find the red publisher in `data/audit/e2e_freshness.json` (or the run's `::warning`), read the stage
entry's `detail`, and fix the earliest broken stage — everything downstream is a consequence:

| red stage | first thing to check |
|---|---|
| fetched | is the upstream issue published? did the lane's fetcher run (schedule + `|| true`)? |
| parsed | is there a raw file with no MD? a `skip_flagged` promote swallowing a new issue? |
| tables | did the parser drop the issue's table (layout change)? does the source print a table every issue? |
| series | is the auto-join step wired in the lane? a new issue shape the join regex misses? |

A recent worked example: Drewry AIS went RED on `fetched`+`parsed` because the fetcher's checkpoint
advanced to Week 45 without the parser keeping up: the corpus holds `*_Week45_2026.pdf` (Product LR2,
Drybulk Capesize, Crude Aframax — fetched Dec 4) and the `Product_LR2` subdir has its Week 45 MD, but
the Crude/Drybulk/LPG subdirs' newest MDs are still 2024/2025 Weeks 48–52, so the newest dated issue
across the whole AIS MD tree is 2026-11-12, 23 days behind the weekly (Tuesday) cadence. The panel
named both stages and the two dates, which pointed straight at the missing per-product parse.

---

## 7. Cadence comes from one place

The publisher list (32 entries: `category_id`, `folder`, `md_dir`, `cadence`, `frequency`,
`series_csvs`, `superseded_by`) is `REGISTRY_DATA` in `scripts/audit/generate_cadence_audit.py`. The
allowed lag per frequency is `ALLOWED_GAP` in `scripts/audit/registry_facts.py`. Edit those, not the
audit — the cadence doc, the registry status, and the e2e panel all read from them.
