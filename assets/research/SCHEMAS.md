# Research Tab — JSON Schemas

The Research tab loads its data lazily from `data/kb_site/` when the user opens the tab.
Every file below is optional: if a file is missing (fetch 404), its section renders the
"Not built yet" empty state — the tab never invents or fabricates data.

Source of truth for shapes: the KB ingest workers that produce `data/kb_site/*`
(accepted 2026-12-04, built 12:06–12:08Z). This file documents the shapes this tab's
renderers consume so producers and consumers stay aligned.

All JSON files live under `data/kb_site/` unless noted. All dates are ISO-8601
`YYYY-MM-DD` strings unless a shape says otherwise. Numeric fields that may be unknown
are `null` — never `0` as a fake value. Every file carries a `meta` block with
`built_at`, `kb_through`, `source_counts`, and `schema_version: "1.0.0"`.

The `?samples=1` URL flag swaps each fetch to `assets/research/samples/<file>.json`
(used by the headless verify harness to exercise renderers against the full real
payloads); without the flag the production files are used verbatim.

---

## 1. `sentiment.json` — Broker Sentiment

**Status: NOT YET PUBLISHED by ingest (fetch 404 → "Not built yet").** Sample exists for
verify. Production shape is expected to match the invented sample below — the renderer
reads `dry_bulk`/`tanker` gauge objects, `segment_rankings`, `broker_matrix`,
`divergences`, `composite_history`, `track_record`.

```json
{
  "as_of": "2026-12-04",
  "dry_bulk": { "label": "Capesize", "gauge": 67, "pct": 67, "prev_4wk": 58, "change_4wk": 9 },
  "tanker":   { "label": "VLCC", "gauge": 42, "pct": 42, "prev_4wk": 51, "change_4wk": -9 },
  "segment_rankings": [
    { "segment": "Capesize", "score": 67, "sentiment": "Bullish", "brokers": 5, "as_of": "2026-12-04" }
  ],
  "broker_matrix": [
    { "broker": "Fearnleys", "segment": "Capesize", "gauge": 72, "as_of": "2026-12-04" }
  ],
  "divergences": [
    { "broker": "Fearnleys", "segment": "Capesize", "gauge": 72, "market_pctile": 97, "note": "Gauge at 72 but market at 97th pctile" }
  ],
  "composite_history": [
    { "date": "2026-11-01", "dry_bulk": 55, "tanker": 48, "bdi": 2890, "bdti": 890 }
  ],
  "track_record": [
    { "published": "2026-09-01", "segment": "Capesize", "gauge": 60, "realized_1m_return_pct": 8.4, "direction": "UP", "hit": true }
  ]
}
```

### Field notes
- `dry_bulk.gauge` / `tanker.gauge`: 0–100, rendered as mega gauge with 4-wk change arrow.
- `change_4wk`: delta vs `prev_4wk`, shown as an up/down arrow.
- `segment_rankings`: sortable by score or sentiment via a UI toggle.
- `broker_matrix`: broker × segment heatmap; value = gauge.
- `divergences`: shown when a broker gauge disagrees with the market percentile.
- `composite_history`: composite vs BDI/BDTI chart. `bdi`/`bdti` optional per row.
- `track_record`: ex-ante published gauges vs realized forward return, hit-rate table.

---

## 2. `timeline.json` — Market Timeline index + shards

Index of segments. Each segment has its own shard under `data/kb_site/timeline/<segment>.json`.
Loaded lazily when the user clicks a segment button (with a stale-segment guard).

```json
{
  "meta": { "built_at": "...", "kb_through": "...", "source_counts": { "p6_nodes": 4810, "p6_kept": 4081, "p6_segments": 18, "cite_ids": 7929 }, "schema_version": "1.0.0", "filler_rule": "...", "segments": ["aframax", "bunkers", "capesize", "coal", "container", "demolition", "grains", "handysize", "iron_ore", "lng", "lpg", "mr_lr", "newbuilding", "panamax", "snp", "suezmax", "supramax", "vlcc"] },
  "citations": {
    "chunk:0000554a883e9de39918e09945b661dd": { "kind": "chunk", "publisher": "Poten & Partners", "title": "The Driver", "date": "2004-10-29", "text": "..." },
    "obs:0a1b2c": { "kind": "obs", "publisher": "Clarksons", "title": "...", "date": "2026-11-09", "text": "..." }
  },
  "segments": {
    "capesize": { "file": "timeline/capesize.json", "nodes": 190 },
    "vlcc":     { "file": "timeline/vlcc.json", "nodes": 214 }
  }
}
```

### `timeline/<segment>.json`

```json
{
  "meta": { "built_at": "...", "kb_through": "...", "segment": "capesize", "nodes": 190 },
  "nodes": [
    {
      "node": "n:4d1fcc4e71766aeb",
      "grain": "year",
      "period": "2004",
      "sentences": [
        { "sentence": "A conference panel cited capesize bulk carriers earning about $10,000 a day ten years earlier versus ...", "cites": ["chunk:0000554a883e9de39918e09945b661dd"] }
      ]
    },
    { "node": "n:...", "grain": "quarter", "period": "2026-Q4", "sentences": [ { "sentence": "...", "cites": ["obs:..."] } ] },
    { "node": "n:...", "grain": "month", "period": "2026-11", "sentences": [ { "sentence": "...", "cites": [] } ] }
  ]
}
```

### Field notes
- `segments` is an object keyed by segment id (18 segments), each with the shard `file`.
- `grain` is one of `year` | `quarter` | `month`. The renderer groups nodes by grain
  into year → quarter → month headings, sorts periods descending, and shows each
  sentence with citation chips resolved through the index `citations` map.
- `cites[]` keys reference `citations` (both `chunk:` and `obs:` prefixes) or
  `data/kb_site/timeline/<segment>.json`-level entries.
- A node with no evidence sentences was dropped by the producer (filler rule) — the
  tab only ever shows real kept nodes.

---

## 3. `scorecard.json` — Forecast Scorecard

```json
{
  "meta": { "built_at": "...", "kb_through": "...", "source_counts": { "forecast_claims": 19428, "matched": 739, "open": 3448, "benchmark_segments": 10 }, "schema_version": "1.0.0", "horizon_rules": ["..."], "benchmark_series": { "vlcc": ["TD3C TCE", "bancosta_freight_rates_series::rate_current | TD3C-TCE MEG-Chinausd/day"] } },
  "by_publisher_segment": [
    { "publisher": "Fearnleys", "segment": "Capesize", "n": 14, "hits": 8, "hit_rate": 0.571, "wilson_95_ci": [0.336, 0.781] }
  ],
  "ranked_publishers": [
    { "publisher": "Fearnleys", "segment": "Capesize", "n": 14, "hits": 8, "hit_rate": 0.571, "wilson_95_ci": [0.336, 0.781] }
  ],
  "open_calls": [
    { "claim_id": "c:...", "publisher": "Fearnleys", "segment": "Capesize", "direction": "UP", "quote": "Capesize rates will push toward 3,400 by quarter-end", "published": "2026-11-20", "reason": "horizon 3M" }
  ],
  "benchmarks": { "vlcc": [ { "claim_id": "c:...", "publisher": "Fearnleys", "segment": "Capesize", "direction": "UP", "quote": "...", "published": "2026-11-20", "reason": "horizon 3M" } ] }
}
```

### Field notes
- `by_publisher_segment` / `ranked_publishers`: rows with `n`, `hits`, `hit_rate`,
  and `wilson_95_ci` (a two-element array — lower/upper Wilson interval). Rendered as
  a sortable table with a 95%-CI bar.
- `open_calls`: not-yet-verified directional claims, up to 25, newest first.
- `benchmarks`: per-segment calls grouped for the benchmark segments table.

---

## 4. `desk.json` — Desk Questions

**Status: NOT YET PUBLISHED by ingest (fetch 404 → "Not built yet").** Sample exists for
verify. Expected shape (accordion of questions):

```json
{
  "as_of": "2026-12-04",
  "questions": [
    {
      "id": "q1",
      "question": "What is driving the recent Capesize backwardation?",
      "answer": "Near-term Atlantic cargo flow ...",
      "sources": [ { "publisher": "Fearnleys", "title": "Weekly Dry Report", "date": "2026-11-27", "url": "https://..." } ],
      "tags": ["capesize", "ffa"],
      "updated": "2026-12-01"
    }
  ]
}
```

Rendered as an accordion (question expands to reveal answer + citation chips).
Fixed footer: **"Research summaries from broker reports; not investment advice."**

---

## 5. `links.json` — Hidden Links

```json
{
  "meta": { "built_at": "...", "kb_through": "...", "source_counts": { "significant_links": 1261, "kept": 7, "excluded_event_bulk": 293179, "dropped_same_family": 1074, "dropped_same_name": 33, "dropped_low_comove": 113, "dropped_no_lag": 5 }, "schema_version": "1.0.0", "selection": "q_value <= 0.10, a != b, kinds comovement|lead_lag; ..." },
  "links": [
    {
      "link_id": "dl:145232",
      "kind": "comovement",
      "a": { "ref": "s:3eb89b1e5b3c81fc", "name": "ssy capesize index series", "family": "freight-dry" },
      "b": { "ref": "s:1577af53b42da1d2", "name": "xclusiv freight benchmarks series", "family": "tc-dry" },
      "stat": 0.7282,
      "p_value": 0.0,
      "q_value": 0.0,
      "lag_months": 0,
      "n": 64,
      "window_from": "2021-08-01",
      "window_to": "2026-11-01",
      "label": "SSY capesize index ↔ Xclusiv freight benchmarks",
      "why_it_might_matter": "Comovement between two dry-bulk freight measures..."
    }
  ]
}
```

### Field notes
- `kind` is `comovement` | `lead_lag`. Rendered as cards with an `a ↔ b` header,
  the stat, `p_value`/`q_value`, `lag_months`, `n`, window, and `why_it_might_matter`.
- Sorted by `q_value` ascending (most significant first).
- `a.family` / `b.family` classify the series (freight-dry, tc-dry, bunkers, iron ore,
  coal, crude, grains, lng, steel, demolition, newbuild, secondhand, cargo volume,
  fleet/orderbook, macro).

---

## 6. `deals.json` — Deals

```json
{
  "meta": { "built_at": "...", "kb_through": "...", "source_counts": { "sales": 34171, "newbuildings": 2117, "demolitions": 4884, "latest_transaction_date": "2026-11-10", "months": 60 }, "schema_version": "1.0.0", "dedup": "transaction rows deduped by mention_count; mention_count = 0 (unconfirmed) rows are dropped", "price_per_age": "linear fit price_usd_m vs (deal year - built year); null when fewer than 3 points" },
  "latest_12_weeks": {
    "sales": [
      {
        "week": "2026-W46",
        "date": "2026-11-09",
        "total": { "count": 60, "median_price_usd_m": 24.2, "with_price": 59, "price_per_age": null },
        "segments": { "unclassified": { "count": 60, "median_price_usd_m": 24.2, "with_price": 59, "price_per_age": null }, "Capesize": { "count": 1, "median_price_usd_m": 35.5, "with_price": 1, "price_per_age": { "n": 1, "reason": "fewer than 3 priced sales with built year" } } }
      }
    ]
  },
  "monthly_5y": {
    "sales": [ { "month": "2026-11", "count": 153, "median_price_usd_m": 22.0, "with_price": 142 } ],
    "newbuildings": [ { "month": "2026-11", "count": 12, "median_price_usd_m": 38.5, "with_price": 12 } ],
    "demolitions": [ { "month": "2026-11", "count": 8, "median_price_usd_m": 490.0, "with_price": 8 } ]
  }
}
```

### Field notes
- `latest_12_weeks.sales`: weekly table (week / date / count / median price USD m /
  with_price / price_per_age). `price_per_age` is `{n, slope_usd_m_per_year, intercept_usd_m, r}`
  or `{n, reason}` when the fit couldn't run.
- `segments` nests per-segment breakdown under each week.
- `monthly_5y`: 60 months of sales / newbuildings / demolitions; the renderer shows the
  last 24 months (newest first).

---

## 7. `broker_series.json` — Broker Data (single file, not sharded)

Contrary to the earlier planned shard layout, the producer emits ONE file with the full
publisher + series map. Per-series history is 3 years thinned to weekly (newest value per
ISO week, max 156 weeks).

```json
{
  "meta": { "built_at": "...", "kb_through": "...", "source_counts": { "publishers": 25, "series": 142 }, "schema_version": "1.0.0", "source": "data/extracted/series/*_series.csv", "history": "3 years thinned to weekly (newest value per ISO week, max 156 weeks)", "staleness": "days between newest series row and the publisher's newest parsed MD" },
  "publishers": ["Advanced", "Affinity", "Agora", "Athenian", "Baltic", "Banchero Costa", "Best", "Breakwave", "Carriers", "Clarksons", "Drewry", "Fearnleys", "Gibson", "GMS", "Hellenic", "Intermodal", "ISM", "Lion", "Poten", "Seabrokers", "Signal", "Singletons", "SSY", "Star", "Xclusiv"],
  "series": {
    "Advanced": [
      {
        "file": "advanced_shipping_demo_sales_series.csv",
        "name": "Advanced Shipping Demo Sales",
        "label": "Global M",
        "unit": "advanced_shipping_demo_sales",
        "frequency": "weekly",
        "last_value": 540.0,
        "last_date": "2026-11-06",
        "history": [ { "week": "2026-W45", "date": "2026-11-06", "value": 540.0 } ],
        "staleness_days": 3,
        "status": "fresh"
      }
    ]
  }
}
```

### Field notes
- `series` is keyed by publisher name; `publishers` is the ordered list (25).
- The renderer shows up to 6 series per publisher card: name, frequency, last_value,
  and a status badge — green "last_date" when fresh, yellow "stale · last_date (Nd old)"
  when stale. `staleness_days`/`status` come from the producer.
- A series with empty `history` renders "No data" — never faked.

---

## 8. `kb_stats.json` — KB corpus statistics

```json
{
  "meta": { "built_at": "...", "kb_through": "...", "source_counts": { "documents": 20704, "chunks": 318232, "claims": 79411, "events": 80409, "entities": 100333, "series": 29827, "observations": 1762388, "transactions": 43412, "links": 294440 }, "schema_version": "1.0.0", "publisher_note": "books and non-public documents (doc_type='book', public_ok=False) are excluded from publisher lists" },
  "counts": { "documents": 20704, "chunks": 318232, "claims": 79411, "events": 80409, "entities": 100333, "series": 29827, "observations": 1762388, "transactions": 43412, "links": 294440 },
  "years_covered": [1986, 2026],
  "claim_kinds": { "view": 45947, "forecast": 22233, "causal": 11231 },
  "last_ingest_by_publisher": { "Affinity Shipbrokers": "2026-11-09T15:04:44.753670", "Fearnleys": "2026-11-09T15:05:44.952242" }
}
```

---

## 9. `data/audit/e2e_freshness.json` — Pipeline Health (site-relative path)

**Status: NOT YET PUBLISHED (fetch 404 → "Not built yet").** Not under `kb_site/`; the tab
fetches this from `data/audit/e2e_freshness.json`. Sample exists for verify. Expected
shape (a color grid at the foot of the tab):

```json
{
  "as_of": "2026-12-04",
  "pipelines": [
    { "id": "ffa_live", "label": "FFA Live Recorder", "status": "GREEN", "latest": "2026-12-04", "expected_cadence_hours": 12, "lag_hours": 3, "detail": "Last tick 06:42 UTC" }
  ]
}
```

### Status colors
- `GREEN` — fresh within cadence.
- `AMBER` — lagging (latest older than expected cadence but recent).
- `RED` — stale / no data in a long window.

---

## Not-built rule

- A 404 on any file (or a `null` payload) renders that section's "Not built yet" empty
  state. Today that is exactly: `sentiment.json`, `desk.json`, and
  `data/audit/e2e_freshness.json` — the ingest does not publish those yet. Everything
  else renders real production data.
- The tab never falls back to the samples files at runtime (only under `?samples=1`),
  so a missing producer file can never masquerade as fabricated content.
