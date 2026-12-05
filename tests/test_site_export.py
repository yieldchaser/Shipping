"""Spot-check site_export numbers against their source rows.

Run:  python -m pytest tests/test_site_export.py -q
(Reads only; opens kb.duckdb read-only and never writes data.)

Each test re-derives a number from the source (DB row or series CSV) and
compares it to what the export in data/kb_site/ contains. This is the
anti-fabrication gate for the W4 static exports.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "data/kb_site"
DB = ROOT / "kb/state/kb.duckdb"


@pytest.fixture(scope="module")
def con():
    c = duckdb.connect(str(DB), read_only=True,
                       config={"memory_limit": "1GB", "threads": "2"})
    yield c
    c.close()


@pytest.fixture(scope="module")
def site():
    return {p.stem: json.loads(p.read_text(encoding="utf-8"))
            for p in [SITE / "timeline.json", SITE / "scorecard.json",
                      SITE / "links.json", SITE / "deals.json",
                      SITE / "broker_series.json", SITE / "kb_stats.json"]}


# ---------------------------------------------------------------- timeline
def test_timeline_citations_resolve_to_source_rows(site, con):
    tl = site["timeline"]
    # pick a citation from the first segment's first node and verify the DB row
    seg = next(iter(tl["segments"]))
    shard = json.loads((SITE / "timeline" / f"{seg}.json").read_text(encoding="utf-8"))
    node = shard["nodes"][0]
    cite_id = node["sentences"][0]["cites"][0]
    cite = tl["citations"][cite_id]

    kind, ref = cite_id.split(":", 1)
    if kind == "obs":
        r = con.execute(
            "select s.name, o.value from observation o join series s on s.series_id=o.series_id where o.obs_id=?",
            [int(ref)]).fetchone()
        assert r is not None
        assert str(r[0]) in cite["text"] or cite["text"].startswith(r[0])
    elif kind == "chunk":
        r = con.execute("select body from chunk where chunk_id=?", [ref]).fetchone()
        assert r is not None
    elif kind == "claim":
        r = con.execute("select text_printed from claim where claim_id=?", [ref]).fetchone()
        assert r is not None
    elif kind == "event":
        r = con.execute("select summary from event where event_id=?", [ref]).fetchone()
        assert r is not None


def test_timeline_node_matches_p6_index(site):
    p6 = json.loads((ROOT / "kb/state/p6/index.json").read_text(encoding="utf-8"))
    tl = site["timeline"]
    seg = next(iter(tl["segments"]))
    shard = json.loads((SITE / "timeline" / f"{seg}.json").read_text(encoding="utf-8"))
    node = shard["nodes"][0]
    src = p6[node["node"]]
    assert node["period"] == src["period"]
    assert node["grain"] == src["grain"]
    # every kept sentence exists in the source (filler may have been dropped)
    src_texts = {s["sentence"] for s in src["sentences"]}
    for s in node["sentences"]:
        assert s["sentence"] in src_texts


# ---------------------------------------------------------------- scorecard
def test_scorecard_matched_claims_all_have_hit_flag(site):
    sc = site["scorecard"]
    for r in sc["recent_resolved"]:
        assert r["hit"] in (True, False)
        assert r["actual"] in ("up", "down", "flat")
        assert r["benchmark"]


def test_scorecard_aggregate_consistent_with_rows(site):
    sc = site["scorecard"]
    # every by_publisher_segment cell must be reproducible from recent+all rows
    # (recent_resolved is a 20-row subset; recompute from a fresh query instead)
    con = duckdb.connect(str(DB), read_only=True,
                         config={"memory_limit": "1GB", "threads": "2"})
    try:
        # pick the largest cell and recompute n/hit from the DB directly
        cell = max(sc["by_publisher_segment"], key=lambda c: c["n"])
        pub, seg, n = cell["publisher"], cell["segment"], cell["n"]
        # count claims by that publisher+segment with direction (rough check:
        # the export further filters to parsed-horizon + resolved benchmark, so
        # n_export <= n_claims)
        claims = con.execute("""
            select count(*) from claim c join document d on d.doc_id=c.doc_id
            where c.kind='forecast' and c.direction in ('up','down','flat')
              and d.publisher_id=? and c.published_at is not null
        """, [pub]).fetchone()[0]
        assert n <= claims, f"export n {n} exceeds claim count {claims}"
        assert 0 <= cell["hit_rate"] <= 1
    finally:
        con.close()


def test_scorecard_ranked_only_n_ge_20(site):
    for r in site["scorecard"]["ranked_publishers"]:
        assert r["n"] >= 20


# ---------------------------------------------------------------- links
def test_links_match_source_rows(site, con):
    links = site["links"]["links"]
    assert 0 < len(links) <= 60
    for link in links[:5]:
        r = con.execute(
            "select stat, q_value, n, kind from discovered_link where link_id=?",
            [link["link_id"]]).fetchone()
        assert r is not None
        assert abs(link["stat"] - r[0]) < 1e-6
        assert link["q_value"] == r[1]
        assert link["n"] == r[2]
        assert link["kind"] == r[3]


def test_links_exclude_bulk_events(site):
    for link in site["links"]["links"]:
        assert link["kind"] in ("comovement", "lead_lag")
        assert link["a"]["name"] != link["b"]["name"]


# ---------------------------------------------------------------- deals
def test_deals_weekly_bucket_matches_view(site, con):
    import datetime as dt
    deals = site["deals"]
    # newest sale week: recompute count from v_sale (mention_count is in the view)
    wk = deals["latest_12_weeks"]["sales"][0]
    monday = dt.date.fromisoformat(wk["date"])
    sunday = monday + dt.timedelta(days=6)
    total = con.execute("""
        select count(*) from v_sale
        where mention_count>0 and date_from between ? and ?
    """, [monday.isoformat(), sunday.isoformat()]).fetchone()[0]
    assert wk["total"]["count"] == total, \
        f"export {wk['total']['count']} != source {total}"


def test_deals_monthly_bucket_matches_view(site, con):
    deals = site["deals"]
    m = deals["monthly_5y"]["sales"][-1]
    total = con.execute("""
        select count(*) from v_sale
        where mention_count>0 and strftime(date_from, '%Y-%m') = ?
    """, [m["month"]]).fetchone()[0]
    assert m["total"]["count"] == total


def test_deals_median_consistent_with_prices(site, con):
    deals = site["deals"]
    m = deals["monthly_5y"]["sales"][-1]
    prices = con.execute("""
        select price from v_sale
        where mention_count>0 and price is not null
          and strftime(date_from, '%Y-%m') = ?
    """, [m["month"]]).fetchall()
    if prices:
        vals = sorted(float(p[0]) for p in prices if p[0] not in (None, "null"))
        if vals:
            n = len(vals)
            med = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
            assert m["total"]["median_price_usd_m"] is not None
            assert abs(m["total"]["median_price_usd_m"] - med) < 1e-6


# ---------------------------------------------------------------- broker series
def test_broker_series_last_value_matches_csv():
    bs = json.loads((SITE / "broker_series.json").read_text(encoding="utf-8"))
    # find the Star Asia demolition series
    series = [s for s in bs["series"].get("Star Asia", [])
              if "demolition" in s["name"].lower()]
    assert series
    s = series[0]
    csv_path = ROOT / "data/extracted/series" / s["file"]
    rows = list(csv.reader(open(csv_path, encoding="utf-8-sig", errors="ignore")))
    hdr = [h.strip() for h in rows[0]]
    # last row with a numeric value in the value column
    date_i = next(i for i, h in enumerate(hdr) if h in ("issue_date", "report_date", "date"))
    num_rows = [r for r in rows[1:] if r and re.match(r"20\d\d-\d\d-\d\d", r[date_i].strip()[:10])]
    assert num_rows
    assert num_rows[-1][date_i].strip()[:10] == s["last_date"]


def test_broker_series_history_is_thinned_and_dated(site):
    bs = site["broker_series"]
    n = 0
    for pub, series in bs["series"].items():
        for s in series:
            n += 1
            assert s["last_date"] is not None
            assert len(s["history"]) <= 156
            if s["history"]:
                assert s["history"][0]["date"] <= s["last_date"]
    assert n > 0


# ---------------------------------------------------------------- kb_stats
def test_stats_counts_match_db(site, con):
    st = site["kb_stats"]["counts"]
    for key, sql in {
        "documents": "select count(*) from document",
        "claims": "select count(*) from claim",
        "events": "select count(*) from event",
        "series": "select count(*) from series",
        "observations": "select count(*) from observation",
        "transactions": "select count(*) from transaction",
    }.items():
        assert st[key] == con.execute(sql).fetchone()[0], f"{key} mismatch"


def test_stats_last_ingest_matches_db(site, con):
    st = site["kb_stats"]["last_ingest_by_publisher"]
    # spot check one publisher
    pub = next(iter(st))
    r = con.execute("select max(ingested_at) from document where publisher_id=? and public_ok",
                    [pub]).fetchone()[0]
    assert st[pub] == r.isoformat() if hasattr(r, "isoformat") else st[pub] == str(r)


# ---------------------------------------------------------------- defect guards
def test_links_no_same_family_pairs(site):
    """Every kept link must be a cross-concept-family discovery (no two
    publishers reporting the same quantity, no index-of)."""
    links = site["links"]["links"]
    assert 0 < len(links) <= 60
    for l in links:
        fa = l.get("a", {}).get("family")
        fb = l.get("b", {}).get("family")
        assert fa and fb, f"unclassified side in {l['link_id']}"
        assert fa != fb, f"same-family pair {l['link_id']}: {fa} == {fb}"
        assert l["why_it_might_matter"], f"missing why in {l['link_id']}"
        if l["kind"] == "comovement":
            assert abs(l["stat"]) >= 0.5 and l["n"] >= 36
    # at most 2 links per family pair
    seen = {}
    for l in links:
        key = tuple(sorted((l["a"]["family"], l["b"]["family"])))
        seen[key] = seen.get(key, 0) + 1
    assert all(v <= 2 for v in seen.values()), seen


BOOK_PUBLISHERS = [
    "Alfred A. Knopf", "Routledge", "Palgrave Macmillan", "Informa UK Ltd.",
    "Reference Literature", "NAMEPA Education Project", "Marine Money, Inc.",
]
# book titles that would appear next to a publisher label if a book doc leaked
BOOK_TITLES = [
    "The Shipping Man", "Shipping Business Unwrapped", "Maritime Economics",
    "The Business of Shipping", "Lloyd's Maritime Atlas", "The Sea and Civilization",
    "Types of Ships", "Handbook of Shipping Finance",
]


def test_no_book_publishers_in_any_export():
    """The repo is public: books (doc_type='book', public_ok=False) must never
    appear in any export, including publisher lists and resolved citations.

    Checks publisher-value fields (not raw body text — "Types of Ships" and
    "Marine Money" are words that legitimately occur in a broker's prose).
    """
    import glob
    import json
    book_pubs = {b.lower() for b in BOOK_PUBLISHERS}
    # only the exports this task produces (timeline.json + shards, scorecard,
    # links, deals, broker_series.json + shards, kb_stats.json); other workers'
    # outputs (library/, _frames/, health.json) are out of scope
    patterns = [
        str(SITE / "*.json"),
        str(SITE / "timeline" / "*.json"),
        str(SITE / "broker_series" / "*.json"),
    ]
    seen = 0
    for pat in patterns:
        for p in glob.glob(pat):
            obj = json.loads(open(p, encoding="utf-8").read())

            def walk(v):
                nonlocal seen
                if isinstance(v, dict):
                    for k, val in v.items():
                        if isinstance(val, str):
                            if k == "publisher" and val.strip().lower() in book_pubs:
                                assert False, f"{p} has book publisher {val}"
                            # citation records: {kind, publisher, title, date, text}
                        else:
                            walk(val)
                elif isinstance(v, list):
                    for it in v:
                        walk(it)

            walk(obj)
            seen += 1
    assert seen > 0, "no exports scanned"


# ------------------------------------------------- audit regressions (2026-12)
def test_wilson_interval_divides_by_denominator_once():
    from kb.site_export_scorecard import _wilson
    lo, hi = _wilson(6 / 20, 20)
    assert round(lo, 4) == 0.1455 and round(hi, 4) == 0.5190


def test_scorecard_ci_matches_wilson_for_every_row(site):
    from kb.site_export_scorecard import _wilson
    for r in site["scorecard"]["by_publisher_segment"]:
        lo, hi = _wilson(r["hits"] / r["n"], r["n"])
        assert r["wilson_95_ci"] == [round(lo, 4), round(hi, 4)]
        assert r["wilson_95_ci"][0] <= r["hit_rate"] <= r["wilson_95_ci"][1]


def test_scorecard_benchmarks_join_renamed_continuations(site):
    meta = site["scorecard"]["meta"]
    assert len(meta["benchmark_joins"]["vlcc"]) == 2
    assert any("BCI 182 TC Average" in n for n in meta["benchmark_joins"]["capesize"])
    # every scored claim carries a benchmark and a horizon; unresolved are never scored
    for r in site["scorecard"]["recent_resolved"]:
        assert r["horizon_days"] is not None and r["horizon_days"] > 0
    for c in site["scorecard"]["open_calls"]:
        assert c["status"] in ("open", "unresolved")


def test_scorecard_no_claim_scored_without_benchmark_data(con, site):
    """Every resolved claim has a benchmark observation near both its dates."""
    import datetime as dt
    from kb.site_export_scorecard import MAX_OBS_GAP_DAYS, _pick_benchmark, _series_at
    for r in site["scorecard"]["recent_resolved"]:
        ids, _ = _pick_benchmark(con, r["segment"])
        end = (dt.date.fromisoformat(r["published"]) + dt.timedelta(days=r["horizon_days"])).isoformat()
        assert _series_at(con, ids, r["published"]) is not None
        assert _series_at(con, ids, end) is not None, (r["claim_id"], MAX_OBS_GAP_DAYS)


def _series_csv_rows(s):
    csv.field_size_limit(10 ** 9)
    with open(ROOT / "data/extracted/series" / s["file"], encoding="utf-8-sig",
              errors="ignore", newline="") as fh:
        return list(csv.DictReader(fh))


def test_broker_series_never_uses_year_week_or_id_columns(site):
    from kb.site_export_broker_series import NON_VALUE_COL
    n = 0
    for pub, series in site["broker_series"]["series"].items():
        for s in series:
            n += 1
            assert not NON_VALUE_COL.search(s["value_col"]), (s["name"], s["value_col"])
            lv = s["last_value"]
            if float(lv).is_integer() and 1990 <= lv <= 2100:
                # only acceptable when that is what the chosen value column really prints
                rows = [r for r in _series_csv_rows(s)
                        if r.get(next(iter(r)), "") is not None]
                vals = {float(str(r[s["value_col"]]).replace(",", "")) for r in rows
                        if re.match(r"^[+-]?[\d,.]+$", str(r.get(s["value_col"], "")).strip())}
                assert lv in vals, (s["name"], lv)
            assert s["status"] in ("fresh", "lagging", "stale", "discontinued")
            assert s["staleness_days"] is not None and s["staleness_days"] >= 0
    assert n > 0


def test_broker_series_last_value_is_value_column_of_newest_row(site):
    checked = 0
    for pub, series in site["broker_series"]["series"].items():
        for s in series:
            rows = _series_csv_rows(s)
            date_cols = [c for c in ("issue_date", "report_date", "published_date", "date",
                                     "print_date", "as_of_date", "week_ending") if rows and c in rows[0]]
            cells = []
            for r in rows:
                if s["last_date"] not in {r[c].strip()[:10] for c in date_cols}:
                    continue
                raw = str(r[s["value_col"]]).strip().replace(",", "")
                m = re.match(r"^([+-]?\d[\d.]*|[+-]?\.\d+)", raw)
                if m:
                    cells.append(float(m.group(1)))
            assert s["last_value"] in cells, (s["name"], s["value_col"], s["last_value"])
            checked += 1
    assert checked > 100


def test_baltic_ncfi_uses_index_current_not_index_prev(site):
    ncfi = [s for v in site["broker_series"]["series"].values() for s in v
            if s["file"] == "baltic_ncfi_series.csv"]
    assert len(ncfi) == 1 and ncfi[0]["value_col"] == "index_current"
    rows = [r for r in _series_csv_rows(ncfi[0]) if r["issue_date"][:10] == ncfi[0]["last_date"]
            and r["route"] == ncfi[0]["series_key"]["route"]]
    assert float(rows[-1]["index_current"]) == ncfi[0]["last_value"]
    assert float(rows[-1]["index_prev"]) != ncfi[0]["last_value"]


def test_broker_series_status_is_cadence_aware(site):
    from kb.site_export_broker_series import _status
    assert _status(3, 7) == "fresh" and _status(14, 7) == "fresh"
    assert _status(30, 7) == "lagging" and _status(60, 7) == "stale"
    assert _status(400, 7) == "discontinued"
    for v in site["broker_series"]["series"].values():
        for s in v:
            assert s["status"] == _status(s["staleness_days"], s["cadence_days"])


def test_deals_meta_states_window_of_each_count(site):
    m = site["deals"]["meta"]
    w = m["windows"]
    for k in ("sales", "newbuildings", "demolitions"):
        monthly = sum(x["total"]["count"] for x in site["deals"]["monthly_5y"][k])
        assert w["monthly_5y"]["counts"][k] == monthly
        assert monthly + w["rows_before_monthly_window"][k] == m["source_counts"][k]
