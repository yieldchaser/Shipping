# Cargo & SSY Audit — 2026-12-04

Worker **W10**. Scope: Part A — SSY Capesize route-wise indices revival;
Part B — Cargo and Trade Flows end-to-end check.

All figures below were read from files on disk or official filings fetched live
(no estimates). Command output is quoted where it matters.

---

## Part A — SSY route-wise indices

### A1. What the brief claimed vs what is true

The brief said the newest SSY Capesize issue in the pipeline was **2026-09-28**.
That is **stale** — it described the *mirror* directory `reports/broker_reports/ssy/`
which no workflow `git add`s (last commit touching it was 2026-10-13,
`396bfee3c9`). The **canonical** corpus and series are current:

| Artifact | Coverage |
|---|---|
| `corpus/01-brokers/ssy/2026/` PDFs | through **2026-11-30** (both basins) |
| `data/extracted/md/ssy/2026/` | through **2026-11-30** |
| `corpus/01-brokers/_digests/ssy/2026/` | 23 files, through **2026-11-30** |
| `data/extracted/series/ssy_route_rates_series.csv` | 5,351 rows, 268 weeks **2021-07-05 → 2026-11-27**, 21 routes |
| `data/extracted/series/ssy_capesize_index_series.csv` | 934 rows (printed_index preferred) |
| `data/extracted/series/ssy_capesize_index_time_series.csv` | 535 rows |

Because `process_knowledge.py` (line 1434) prefers `_digests` over the mirror,
the stale mirror is harmless. **No fetcher or workflow break.**

### A2. Live check: HSN publishes SSY through 11-30

`GET https://hellenicshippingnews.com/wp-json/wp/v2/posts?categories=123`
returns posts `1157713` / `1157714` = SSY Weekly 11-30 (Atlantic + Pacific).
No URL-pattern or category change.

### A3. Single genuine source gap

The **2026-10-02** week is **Atlantic-only**. Pacific was never published by HSN
for that week (verified via live API, `categories=123` + `search=SSY CAPESIZE`);
the series correctly shows Atlantic-only that week. Not a pipeline error.

### A4. Validation: 10/10 values match the PDF text

From `ssy_30_11_2026_*_atlantic.pdf` / `_pacific.pdf` (PyMuPDF text extraction):

| Basin | Route | Series $/t | PDF $/t |
|---|---|---|---|
| Atlantic | NARVIK/ROTTERDAM | 9.90 | 9.90 |
| Atlantic | TUBARAO/ROTTERDAM | 18.10 | 18.10 |
| Atlantic | RICHARDS BAY/ROTTERDAM | 19.55 | 19.55 |
| Atlantic | NOUADHIBOU/QINGDAO | 36.75 | 36.75 |
| Atlantic | TUBARAO/QINGDAO | 35.45 | 35.45 |
| Pacific | RICHARDS BAY/MUNDRA | 17.70 | 17.70 |
| Pacific | DAMPIER/QINGDAO | 16.00 | 16.00 |
| Pacific | SALDAHNA BAY/QINGDAO | 26.65 | 26.65 |
| Pacific | RICHARDS BAY/FANGCHENG | 26.25 | 26.25 |
| Pacific | CAPE LAMBERT/ROTTERDAM | 19.50 | 19.50 |

Index 11-27: Atlantic 15,177 → 15,761; Pacific 10,392 → 11,011 (matches
`ssy_capesize_index_series.csv` `printed_index`).

### A5. Deliverable: `data/kb_site/ssy_routes.json`

New build script **`scripts/acquire/build_ssy_routes_kb.py`** (read-only over
existing series + Fearnleys/Baltic view JSONs) → `data/kb_site/ssy_routes.json`
(3,147,898 bytes; **21 routes + 2 indices**; `meta.series_id = ssy_routes`).

Per route: full weekly $/t history, latest value, w/w & 4-week change, cargo
size / weight %, issue dates, and **equivalents**:

- `ATLANTIC::TUBARAO/QINGDAO` ↔ Fearnleys `CAPESIZE_TUBARAO_QINGDAO`
  (tsid 10001; last 35.023 @ 12-03) + Baltic C3 (last 35.02 @ 12-03)
- `PACIFIC::DAMPIER/QINGDAO` ↔ Fearnleys `CAPESIZE_AUSTRALIA_CHINA`
  (tsid 10002; last 15.55) + Baltic C5 (last 15.55)
- `PACIFIC::NSW/ZHOUSHAN`, `RICHARDS BAY/MUNDRA` ↔ Fearnleys
  `CAPESIZE_NEWCASTLE_QINGDAO`

Indices: Atlantic chart 530 pts, last 15761.0; Pacific 404 pts, last 11011.0
(uses `printed_index`, not the re-computed `value` — the two differ slightly,
e.g. Pacific 11-27 printed 11011.0 vs value 11004.1).

Spot check (from the file):
`TUBARAO/QINGDAO latest=35.45 change_ww=+0.75 change_4w=-1.4`;
Fearnleys last pt `[1796256000000, 35.023]`.

**Backfill:** none needed — the series already joins every published week
through 11-27. The only missing week (Pacific 10-02) is a source gap.

---

## Part B — Cargo & Trade Flows end-to-end

### B1. SGX iron ore fix (commit `139e09b281`) — VERIFIED GOOD

`data/commodities/sgx_iron_ore_continuous_daily.csv` (2,289 rows):
- 22 rows since 11-01, **0 Sunday rows**
- M1 rolls **FEFX26 → FEFZ26 on 2026-12-01**
- 12-03: M1 FEFZ26 **92.19**, volume 26,254, OI 341,055

`data/commodities/sgx_iron_ore_forward_curve.csv` (37 rows, all 2026-12-03):
Dec-2026 `FEFZ26` **92.19 / vol 26,254 / OI 341,055** — matches the continuous
series exactly. Term structure Backwardation (slope −4.91%).

### B2. Cargo HUD KPIs — all current

From `data/cargo/cargo_frontend_summary.json` (regenerated 2026-12-04T12:35:16Z):

| HUD KPI | Value | Source | Latest |
|---|---|---|---|
| Iron Ore | 63.1 Mt/mo | pilbara_iron_ore_monthly_raw | 2026-10 |
| US grains | 37.6 Mt | usda top_destinations outstanding | wk 46 (2026-11-12) |
| Fixtures | 452k / 74.3% | commodity_flow_matrix | 2026-09 |
| C3−C5 spread | +$19.70/MT | C3 34.8 − C5 15.1 | 2026-12 |

### B3. Flagship pairs — volume current, freight current

| Pair | Volume | Freight |
|---|---|---|
| brazil_c3 | 33.78 Mt @ 2026-10 | C3 34.8 @ 2026-12 |
| pilbara_c5 | 48.165 Mt @ 2026-10 | C5 15.1 @ 2026-12 |
| dampier_c5 | 17.23 Mt @ 2026-10 | C5 15.1 @ 2026-12 |
| newcastle_coal | 14.2734 Mt @ 2026-10 | Newcastle 21.44 @ 2026-12 |
| usg_grain | 7.92 Mt @ 2026-10 | USG-Japan 32.29 @ 2026-12 |
| guinea_cape | 15.2 Mt @ 2026-10 | — |

### B4. Panel-by-panel status table

| Panel | Source | Latest | Status | Fix / note |
|---|---|---|---|---|
| Pilbara iron ore | PPA Harbor Master | 2026-10 | ✅ LIVE | — |
| Newcastle coal | TfNSW / Port of Newcastle | 2026-10 | ✅ LIVE | brief's "Aug" was old snapshot; envelope reads Oct |
| Brazil exports | MDIC ComexStat | 2026-10 | ✅ LIVE | — |
| Argentina grain | MAGyP | 2026-10 | ✅ LIVE | — |
| Guinea bauxite | GACC mirror | 2026-10 | ✅ LIVE | mirror; direct source PARTIAL |
| World steel | worldsteel | 2026-10 | ✅ LIVE | — |
| Minor bulks | GACC/TurkStat/UN/PSA/MDIC/DGCI&S | 2026-10 | ✅ LIVE | — |
| China customs bulletin | GACC | 2026-10 | ✅ LIVE | — |
| Who feeds China | GACC mirror | 2026-10 | ✅ LIVE | USD disclaimer |
| Brazil destinations | ComexStat dest | 2026-10 | ✅ LIVE | — |
| US crude exports | EIA WCREXUS2 | wk 2026-11-20 | ✅ LIVE | — |
| USDA export commitments | FAS | wk 46 (2026-11-12) | ✅ LIVE | — |
| USDA grain inspections | FAS | wk 47 (2026-11-19) | ✅ LIVE | — |
| USDA loading queues | FAS | 2026-11-19 | ✅ LIVE | — |
| US vs Brazil landed costs | USDA (g9w7-d2kh) | 2025 Q4 (12/31/2025) | ⚠️ SOURCE LAG | **source itself ends 2025-12-31** — verified live 651 rows; not a fetcher bug |
| **Major miners** | SEC EDGAR / ASX | **2026 Q2 → Q3** | 🔧 **FIXED** | backfill script appended 4 verified Q3 rows (below) |
| Indonesia coal | BPS dataexim API | 2026-08 | ⚠️ SOURCE LAG | BPS ~2-month publication lag; workflow runs succeed, file unchanged → API has no Sep yet |
| Australia REQ | DISR REQ | 2026 Q1 | ⚠️ FETCHER CACHE STALE | fetcher falls back to cached `req_jun2026_hist.xlsx`; Sep 2026 edition URL not found (industry.gov.au timeout / 404) |

### B5. Major-miners Q3 2026 backfill (the one actionable fix)

Root cause of the Q3 gap: `scripts/scrapers/fetch_major_miners_production.py`
builds the CSV purely from a hardcoded `OFFICIAL_FILINGS_REGISTRY` ending at
2026 Q2; `fetch_sec_filings()` only logs new 6-Ks, never auto-appends.

**New file** `scripts/acquire/backfill_major_miners_2026q3.py` appends the four
verified Q3 rows; ran it, then regenerated the cache:

```
$ python scripts/acquire/backfill_major_miners_2026q3.py
appended 4 rows -> data/commodities/major_miners_quarterly_shipments.csv (44 rows total)
  BHP        prod100pct=71.9   ship100pct=''       eq=66.306 ...
  Fortescue  prod100pct=48.8   ship100pct=46.8     eq=46.0   ...
  Rio Tinto  prod100pct=''     ship100pct=90.77    eq=''     pilbarap=83.437  pilbaras=85.681
  Vale       prod100pct=88.4   ship100pct=86.3     eq=''     ...

$ python scripts/cargo/build_cargo_cache.py
Successfully generated data/cargo/cargo_frontend_summary.json (2793.5 KB)
```

`miners_quarterly` now shows **2026 Q3**:
`vale_mt=86.3 rio_tinto_mt=85.68 bhp_mt=66.31 fmg_mt=46.8 total_mt=285.09`
(has_illustrative=false, all EDGAR/ASX provenance).

Q3 numbers all read from official filings:

| Miner | Q3 2026 (from filing) | Filing |
|---|---|---|
| Vale | production 88.4 Mt, sales 86.3 Mt | 6-K 10-29 (`0001292814-26-005058`) |
| Rio Tinto | Pilbara prod 83,437 kt; Pilbara ship 85,681 kt; global prod 89,705 kt; global sales 90,770 kt | Q3 ops review (`0000863064-26-000041`) |
| BHP | WAIO equity prod 64,299 kt; 100% basis 71.9 Mt; equity sales 66,306 kt | Op review 30-Sep-26 (`0001193125-26-426886`) |
| Fortescue | ore mined 62.7 Mt; processed 48.8 Mt; shipped 46.8 Mt (100% / FMG share 46.0 Mt); C1 $21.98/wmt | Sep-2026 Quarterly Production Report (ASX `03151489`) |

**CAVEAT:** the weekly `upstream_commodity_flows.yml` re-runs the registry-based
fetcher, which will **drop** these Q3 rows unless W5 either adds 2026 Q3 to the
registry or wires this backfill script in after the fetcher step. This is the
single follow-up that keeps the fix durable.

---

## Files produced

| File | Purpose |
|---|---|
| `scripts/acquire/build_ssy_routes_kb.py` | builds `data/kb_site/ssy_routes.json` |
| `data/kb_site/ssy_routes.json` | 21 SSY routes + 2 indices, equivalents (3,147,898 B) |
| `scripts/acquire/backfill_major_miners_2026q3.py` | appends 4 verified Q3 miner rows |
| `data/commodities/major_miners_quarterly_shipments.csv` | now 44 rows incl 2026 Q3 |
| `data/cargo/cargo_frontend_summary.json`, `cargo_cache.json` | regenerated |
| `docs/CARGO_SSY_AUDIT_2026-12-04.md` | this file |

## Open items / follow-ups

1. **REQ Sep-2026 edition** — industry.gov.au unreachable from CI; needs either
   the live workbook URL working again or a manual drop of the Sep edition into
   `data/cache/`. Source lag, not data corruption.
2. **Indonesia coal 2026-09** — BPS API publication lag; re-run
   `fetch_bps_exim.py` (needs `BPS_API_KEY` CI secret) in ~2 weeks; verify the
   API actually returns Sep before assigning a fix.
3. **US vs Brazil landed costs** — USDA dataset itself ends 2025-12-31; wait for
   the agency to update, or drop the panel.
4. **Major-miners durability** — the registry fetcher must be extended to 2026 Q3
   (W5) or the backfill script wired in, or next Monday's run will revert Q3.
