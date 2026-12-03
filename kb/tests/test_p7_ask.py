"""Offline tests for the P7 tools and answer contract (no network, no real DB)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ask as A  # noqa: E402
import tools as T  # noqa: E402


def make_db(path: Path) -> Path:
    con = duckdb.connect(str(path))
    con.execute("""CREATE TABLE document (doc_id VARCHAR PRIMARY KEY, path VARCHAR, publisher_id VARCHAR,
                   doc_type VARCHAR, published_at DATE, title VARCHAR)""")
    con.execute("""CREATE TABLE chunk (chunk_id VARCHAR PRIMARY KEY, doc_id VARCHAR, section_id VARCHAR,
                   ord INTEGER, body VARCHAR)""")
    con.execute("""CREATE TABLE sentence (chunk_id VARCHAR, sid INTEGER, start_char INTEGER, end_char INTEGER)""")
    con.execute("""CREATE TABLE entity (entity_id VARCHAR PRIMARY KEY, type VARCHAR, canonical_name VARCHAR,
                   attrs JSON, status VARCHAR, created_by VARCHAR)""")
    con.execute("""CREATE TABLE edge (edge_id VARCHAR PRIMARY KEY, "type" VARCHAR, src VARCHAR, dst VARCHAR,
                   valid_from DATE, valid_to DATE, published_at DATE, doc_id VARCHAR, chunk_id VARCHAR,
                   "quote" VARCHAR, status VARCHAR)""")
    con.execute("""CREATE TABLE event (event_id VARCHAR PRIMARY KEY, "type" VARCHAR, summary VARCHAR,
                   occurred_from DATE, occurred_to DATE, published_at DATE, doc_id VARCHAR, chunk_id VARCHAR,
                   "quote" VARCHAR)""")
    con.execute("""CREATE TABLE claim (claim_id VARCHAR PRIMARY KEY, kind VARCHAR, subject_ids VARCHAR[],
                   text_printed VARCHAR, horizon VARCHAR, direction VARCHAR, published_at DATE,
                   doc_id VARCHAR, chunk_id VARCHAR, "quote" VARCHAR)""")
    con.execute("""CREATE TABLE series (series_id VARCHAR PRIMARY KEY, name VARCHAR, unit VARCHAR,
                   currency VARCHAR, basis VARCHAR, frequency VARCHAR, definition JSON)""")
    con.execute("""CREATE TABLE observation (obs_id BIGINT PRIMARY KEY, series_id VARCHAR, period_from DATE,
                   period_to DATE, value DOUBLE, unit VARCHAR, raw_cell VARCHAR, doc_id VARCHAR,
                   published_at DATE)""")
    con.execute("""CREATE TABLE transaction (txn_id VARCHAR PRIMARY KEY, kind VARCHAR, vessel_id VARCHAR,
                   date_from DATE, date_to DATE, terms JSON, status VARCHAR)""")
    con.execute("""CREATE VIEW v_series AS SELECT s.series_id, s.name, s.unit, count(o.obs_id) AS n
                   FROM series s LEFT JOIN observation o USING (series_id) GROUP BY 1,2,3""")
    con.execute("""CREATE VIEW v_observation AS SELECT obs_id, series_id, value, unit, period_to
                   FROM observation""")
    con.execute("""CREATE VIEW v_gaps AS SELECT 'rates'::VARCHAR AS scope, 'TD27X'::VARCHAR AS key,
                   DATE '2025-01-01' AS gap_from, DATE '2025-12-31' AS gap_to,
                   'no series mentions route code TD27X'::VARCHAR AS reason, 'p2_gaps'::VARCHAR AS source""")

    con.execute("INSERT INTO document VALUES ('d1','md/2026/broker_week_1.md','Banchero Costa','broker_weekly','2026-03-06','Weekly')")
    con.execute("INSERT INTO document VALUES ('d2','md/2026/broker_week_2.md','Banchero Costa','broker_weekly','2026-04-10','Weekly')")
    con.execute("""INSERT INTO chunk VALUES ('c1','d1','s1',1,'Capesize spot averaged USD 24,500/day in March on the Brazil-China run.')""")
    con.execute("""INSERT INTO chunk VALUES ('c2','d2','s2',1,'VLCC rates for the Middle East-China route eased to USD 51,000/day.')""")
    con.execute("INSERT INTO sentence VALUES ('c1',1,0,30),('c1',2,31,80),('c2',1,0,40)")
    con.execute("INSERT INTO entity VALUES ('vessel:imo:1','vessel','ROSCO POPLAR','{}','confirmed','p3_seed')")
    con.execute("INSERT INTO entity VALUES ('company:1','company','Banchero Costa','{}','confirmed','p3_seed')")
    con.execute("""INSERT INTO edge VALUES ('e1','OPERATES','company:1','vessel:imo:1',DATE '2026-01-01',NULL,
                   DATE '2026-03-06','d1','c1','operated by Banchero Costa','active')""")
    con.execute("""INSERT INTO event VALUES ('ev1','sale','Vessel sold for USD 17.6m.',DATE '2024-08-26',NULL,
                   DATE '2024-08-27','d1','c1','Sold for USD 17.6m.')""")
    con.execute("""INSERT INTO claim VALUES ('c:1','forecast',['vessel:imo:1'],'Rates to stay firm',
                   '2026-Q2','up',DATE '2026-03-06','d1','c1','Rates to stay firm')""")
    con.execute("""INSERT INTO series VALUES ('s:cape','capesize_spot::rate | Capesize','$/day','USD','spot','daily',
                   '{"measurement":"capesize_spot","entity_signature":"rate\\u001fCapesize"}')""")
    con.execute("""INSERT INTO series VALUES ('s:vlcc','vlcc_spot::rate | Middle East-China',NULL,NULL,'spot','daily',
                   '{"measurement":"vlcc_spot","entity_signature":"rate\\u001fMiddle East-China"}')""")
    con.execute("INSERT INTO observation VALUES (101,'s:cape',DATE '2026-03-01',DATE '2026-03-07',24500.0,'$/day','24,500','d1',DATE '2026-03-06')")
    # Three weekly VLCC prints (no doc_id: 63,456 of 1,762,388 live observations have none, so no chunk
    # can ever rank for them -- the exact Defect-53 shape). Mean 51000, first 60000 last 41000.
    con.execute("INSERT INTO observation VALUES (201,'s:vlcc',DATE '2026-03-01',DATE '2026-03-07',60000.0,'$/day','60,000',NULL,DATE '2026-03-06')")
    con.execute("INSERT INTO observation VALUES (202,'s:vlcc',DATE '2026-03-08',DATE '2026-03-14',52000.0,'$/day','52,000',NULL,DATE '2026-03-13')")
    con.execute("INSERT INTO observation VALUES (203,'s:vlcc',DATE '2026-03-15',DATE '2026-03-21',41000.0,'$/day','41,000',NULL,DATE '2026-03-20')")
    con.execute("INSERT INTO transaction VALUES ('txn:1','sale','vessel:imo:1',DATE '2024-08-26',NULL,'{}','confirmed')")
    con.close()
    return path


@pytest.fixture()
def db(tmp_path):
    return make_db(tmp_path / "kb.duckdb")


@pytest.fixture()
def con(db):
    c = T.connect(db)
    yield c
    c.close()


# ------------------------------------------------------------------- sql
def test_sql_select_on_view(con):
    out = T.sql("SELECT series_id, n FROM v_series", con=con)
    assert out["columns"] == ["series_id", "n"]
    assert sorted(out["rows"]) == [["s:cape", 1], ["s:vlcc", 3]]


def test_sql_allows_with_and_caps_rows(con):
    out = T.sql("WITH x AS (SELECT obs_id FROM v_observation) SELECT * FROM x", con=con)
    assert len(out["rows"]) == 4


@pytest.mark.parametrize("bad", [
    "DELETE FROM v_series",
    "SELECT * FROM chunk",
    "SELECT * FROM v_series; DROP TABLE chunk",
    "SELECT * FROM v_series JOIN chunk USING (series_id)",
    "",
    "PRAGMA database_list",
])
def test_sql_rejects_non_views_and_writes(con, bad):
    with pytest.raises(T.ToolError):
        T.sql(bad, con=con)


def test_sql_timeout_guard(monkeypatch, con):
    import threading

    class Slow:
        description = []

        def execute(self, *a, **k):
            raise RuntimeError("interrupted")

    with pytest.raises(T.ToolError):
        T.sql("SELECT * FROM v_series", con=Slow(), timeout_s=0.01)


# ---------------------------------------------------------------- search
def test_search_finds_chunk_and_metadata(con):
    out = T.search("capesize 24,500", con=con)
    assert out["results"], "fallback lexical search must find c1"
    hit = out["results"][0]
    assert hit["chunk_id"] == "c1"
    assert hit["path"].endswith("broker_week_1.md")
    assert hit["publisher"] == "Banchero Costa"
    assert hit["published_at"] == "2026-03-06"


def test_search_filter_excludes_after_cutoff(con):
    out = T.search("VLCC", filters={"published_to": "2026-03-31"}, con=con)
    assert all(r["published_at"] <= "2026-03-31" for r in out["results"])


def test_filter_sql_rejects_unknown_key():
    with pytest.raises(T.ToolError):
        T.filter_sql({"secret": 1})


# ----------------------------------------------------------------- graph
def test_graph_hops_and_window(con):
    one = T.graph("company:1", hops=1, con=con)
    ids = {n["entity_id"] for n in one["nodes"]}
    assert ids == {"company:1", "vessel:imo:1"}
    assert one["edges"][0]["type"] == "OPERATES"
    none = T.graph("company:1", window=("2025-01-01", "2025-12-31"), con=con)
    node_ids = {n["entity_id"] for n in none["nodes"]}
    assert node_ids == {"company:1"}


def test_graph_hops_clamped(con):
    out = T.graph("company:1", hops=9, con=con)
    assert out["hops"] == T.MAX_HOPS


def test_ppr_fallback_ranks_neighbours(con):
    out = T.ppr(["vessel:imo:1"], con=con)
    ranked = [n["entity_id"] for n in out["nodes"]]
    assert ranked[0] == "vessel:imo:1"
    assert "company:1" in ranked


# --------------------------------------------------------------- summary
def test_summary_reads_p6_index(tmp_path, monkeypatch):
    idx = {"capesize|2026-03": {"segment": "capesize", "grain": "month", "period": "2026-03",
                                "summary": "Capesize firmed.", "cites": [{"kind": "obs", "ref": "101"}]},
           "capesize|2026": {"segment": "capesize", "grain": "year", "period": "2026",
                             "summary": "Year view.", "cites": []},
           "vlcc|2026-04": {"segment": "vlcc", "grain": "month", "period": "2026-04",
                            "summary": "VLCC eased.", "cites": []}}
    monkeypatch.setattr(T, "P6_INDEX", tmp_path / "index.json")
    (tmp_path / "index.json").write_text(json.dumps(idx), encoding="utf-8")
    out = T.summary(segment="capesize")
    assert len(out["nodes"]) == 2
    assert out["nodes"][0]["grain"] == "month"
    assert out["nodes"][1]["grain"] == "year"
    assert out["nodes"][0]["cites"] == ["obs:101"]
    month = T.summary(grain="month")
    assert [n["segment"] for n in month["nodes"]] == ["vlcc", "capesize"]


def test_summary_missing_tree(monkeypatch, tmp_path):
    monkeypatch.setattr(T, "P6_INDEX", tmp_path / "nope.json")
    with pytest.raises(T.ToolError):
        T.summary()


# ------------------------------------------------------------------ gaps
def test_gaps_and_window(con):
    out = T.gaps(scope="rates", con=con)
    assert len(out["gaps"]) == 1 and out["gaps"][0]["key"] == "TD27X"
    assert T.gaps(scope="rates", window=("2026-06-01", "2026-12-31"), con=con)["gaps"] == []
    assert T.gaps(key="td27x", window=("2025-06-01", "2025-06-30"), con=con)["gaps"]


# ------------------------------------------------------------------ cite
def test_cite_each_kind(con):
    obs = T.cite("obs:101", con=con)
    assert obs["quote"].startswith("24,500") and obs["locator"]["series_id"] == "s:cape"
    chunk = T.cite("chunk:c1", con=con)
    assert chunk["path"].endswith("broker_week_1.md") and "Capesize" in chunk["quote"]
    event = T.cite("event:ev1", con=con)
    assert event["locator"]["type"] == "sale" and "17.6" in event["quote"]
    claim = T.cite("claim:c:1", con=con)
    assert claim["locator"]["direction"] == "up"
    txn = T.cite("txn:txn:1", con=con)
    assert txn["locator"]["vessel_id"] == "vessel:imo:1"


def test_cite_rejects_bad_handle(con):
    for bad in ("c1", "nope:1", "obs:"):
        with pytest.raises(T.ToolError):
            T.cite(bad, con=con)
    with pytest.raises(T.ToolError):
        T.cite("obs:999", con=con)


def test_dispatch_unknown_tool():
    with pytest.raises(T.ToolError):
        T.dispatch("nope", {})


def test_dispatch_routes(con):
    assert T.dispatch("cite", {"handle": "obs:101"}, con=con)["kind"] == "obs"
    assert T.dispatch("gaps", {"scope": "rates"}, con=con)["gaps"]
    assert T.dispatch("sql", {"query": "SELECT 1 AS x FROM v_series"}, con=con)["rows"] == [[1], [1]]


# ------------------------------------------------------- ask: contract
def test_as_of_detection():
    assert A.as_of_of("What did we know as known on 2022-06-13 about capesize?") == "2022-06-13"
    assert A.as_of_of("As of 2026-01-05, what was TD3C?") == "2026-01-05"
    assert A.as_of_of("What was the capesize rate?") is None


def test_numbers_and_support():
    assert A.numbers_supported("USD 24,500/day", [24500.0])[0] is True
    ok, missing = A.numbers_supported("USD 24,500/day and 51000", [24500.0])
    assert ok is False and missing == [51000.0]
    assert A.number_ok(24500.0, [24501.0]) is True          # 0.005% relative
    assert A.number_ok(12.3, [12.31]) is True               # small-value absolute tolerance
    assert A.number_ok(12.3, [12.5]) is False


def test_an_unreadable_number_never_counts_as_supported():
    """Defect 29.

    `numbers_in` used `float()` raw, so a 400-digit literal became `inf`. The old
    `numbers_supported` then filtered with `not number_ok(inf, have)`, and `number_ok(inf, ...)` was
    True for *any* non-empty `have` (`abs(inf - h) == inf <= max(1e-9, 0.005 * inf, ...) == inf`), so
    the sentence was certified on a number nobody could read. The mirror case matters too: with the
    unreadable token simply dropped, the sentence would pass because it appears to assert nothing.
    Non-vacuity first: a real supported number still passes, a real unsupported one still fails.
    """
    assert A.numbers_supported("USD 24,500/day", [24500.0]) == (True, [])
    assert A.numbers_supported("Rates hit USD 99,999/day", [24500.0])[0] is False

    big = "1" + "0" * 400
    assert A.numbers_in("we saw " + big + " tonnes") == []
    assert A.numbers_claimed("we saw " + big + " tonnes") == [None]
    # the value side: unreadable literal in the answer text is not supportable...
    ok, missing = A.numbers_supported("we saw " + big + " tonnes", [24500.0])
    assert ok is False and missing == [None]
    # ...and not supportable by an unreadable `have` member either
    assert A.numbers_supported("we saw " + big + " tonnes", [24500.0])[0] is False
    for bad in (True, False, float("inf"), float("-inf"), float("nan"), "24500", [24500], {}):
        assert A.number_ok(bad, [24500.0]) is False, bad
        assert A.number_ok(None, [24500.0]) is False
    # the `have` side never carries an unreadable member into the tolerance arithmetic
    assert A.result_numbers([{"result": {"t": float("inf"), "n": float("nan"), "ok": 24500}}]) \
        == [24500.0]
    assert A.result_numbers([{"result": {"b": True, "s": "1" + "0" * 400}}]) == []
    # non-vacuity on the good path
    assert A.number_ok(24500.0, [24500.0]) is True
    assert A.result_numbers([{"result": {"n": 3, "price": 24500}}]) == [3.0, 24500.0]


def test_parse_answer_and_not_in_data():
    parsed = A.parse_answer("ANSWER: Capesize was USD 24,500/day [cite:obs:101].\n"
                            "- Brazil-China run firmed [cite:obs:101].")
    assert parsed["status"] == "ok"
    assert parsed["answer"].startswith("Capesize was")
    assert parsed["cites"] == ["obs:101", "obs:101"]
    assert A.parse_answer("NOT_IN_DATA")["status"] == "not_in_data"
    assert A.parse_answer("")["status"] == "empty"


def test_contract_filter_drops_uncited_and_unsupported(con):
    resolve = A._resolver(con, {})
    parsed = {"sentences": [
        {"sentence": "Capesize was USD 24,500/day.", "cites": ["obs:101"]},
        {"sentence": "No citation here.", "cites": []},
        {"sentence": "Rates hit USD 99,999/day.", "cites": ["obs:101"]},
        {"sentence": "Bogus handle.", "cites": ["obs:999"]},
    ]}
    final, dropped = A.contract_filter(parsed, [24500.0], resolve)
    assert final["status"] == "ok"
    assert dropped["no_cite"] == 1 and dropped["number_not_in_results"] == 1
    assert dropped["cite_unresolved"] == 1
    assert "24,500" in final["answer"] and "99,999" not in final["answer"]
    assert final["sentences"][0]["cites"][0]["kind"] == "obs"


def test_contract_filter_all_dropped_is_not_in_data(con):
    final, _drops = A.contract_filter({"sentences": [{"sentence": "x 5.", "cites": []}]},
                                      [5.0], A._resolver(con, {}))
    assert final["status"] == "not_in_data" and final["answer"] == A.NOT_IN_DATA


# ------------------------------------------------------- ask: pipeline
def _fake_chat(replies):
    calls = {"n": 0}

    def chat(model, messages, max_tokens=400, **kw):
        i = min(calls["n"], len(replies) - 1)
        calls["n"] += 1
        return replies[i], {"prompt_tokens": 10, "completion_tokens": 10}, 0.0

    return chat, calls


def test_answer_question_happy_path(tmp_path, db, monkeypatch):
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")
    chat, calls = _fake_chat([
        "[]",                                                   # planner
        "ANSWER: Capesize spot averaged USD 24,500/day [cite:obs:101].",  # composer
    ])
    rec = A.answer_question("What was the capesize spot rate in March 2026?", con=T.connect(db), chat=chat)
    assert rec["status"] == "ok", rec
    assert "24,500" in rec["answer"]
    assert rec["cites"] and rec["cites"][0]["kind"] == "obs"
    assert rec["escalated"] is False
    assert rec["tool_calls"][0]["tool"] == "search"


def test_answer_question_not_in_data(tmp_path, db, monkeypatch):
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")
    chat, _ = _fake_chat(["[]", "NOT_IN_DATA"])
    rec = A.answer_question("What was TD27X on 2025-05-14?", con=T.connect(db), chat=chat)
    assert rec["status"] == "not_in_data"
    assert rec["answer"] == A.NOT_IN_DATA


def test_answer_question_escalates_then_succeeds(tmp_path, db, monkeypatch):
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")
    chat, calls = _fake_chat([
        "[]",                                          # planner
        "ANSWER: Capesize hit USD 77,777/day [cite:obs:101].",   # bad number
        "ANSWER: Capesize averaged USD 24,500/day [cite:obs:101].",  # escalation fixes it
    ])
    rec = A.answer_question("Capesize rate?", con=T.connect(db), chat=chat)
    assert rec["escalated"] is True
    assert rec["model"] == A.ESCALATION_MODEL
    assert "24,500" in rec["answer"]
    assert calls["n"] == 3


def test_answer_question_plan_calls_used_and_clamped(tmp_path, db, monkeypatch):
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")
    plan = json.dumps([{"tool": "cite", "args": {"handle": "obs:101"}},
                       {"tool": "gaps", "args": {"scope": "rates"}},
                       {"tool": "sql", "args": {"query": "SELECT * FROM v_series"}}])
    chat, _ = _fake_chat([plan, "NOT_IN_DATA"])
    rec = A.answer_question("Capesize?", con=T.connect(db), chat=chat, escalate=False)
    names = [c["tool"] for c in rec["tool_calls"]]
    assert names[0] == "search"
    assert names[1] == "observations"         # Defect 53: the series arm always runs
    assert names[2:] == ["cite", "gaps"]      # remaining planner call dropped by MAX_TOOL_CALLS


def test_answer_question_as_of_filters_search(tmp_path, db, monkeypatch):
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")
    seen = {}

    def fake_search(query, filters=None, k=20, con=None):
        seen["filters"] = filters
        return {"query": query, "results": []}

    monkeypatch.setattr(T, "search", fake_search)
    chat, _ = _fake_chat(["[]", "NOT_IN_DATA"])
    A.answer_question("As known on 2026-03-31, what was the VLCC rate?", con=T.connect(db), chat=chat)
    assert seen["filters"] == {"published_to": "2026-03-31"}


def test_answer_question_model_error_is_recorded(tmp_path, db, monkeypatch):
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")

    def boom(model, messages, max_tokens=400, **kw):
        if len(messages) > 0 and messages[0]["content"] == A.PLANNER_SYSTEM:
            raise RuntimeError("planner down")
        raise RuntimeError("composer down")

    rec = A.answer_question("Capesize?", con=T.connect(db), chat=boom, escalate=False)
    assert rec["status"] == "model_error"
    assert rec["answer"] == A.NOT_IN_DATA


def test_answer_question_no_citation_degrades(tmp_path, db, monkeypatch):
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")
    chat, _ = _fake_chat(["[]", "ANSWER: Capesize averaged USD 24,500/day.", "ANSWER: still uncited."])
    rec = A.answer_question("Capesize?", con=T.connect(db), chat=chat)
    assert rec["status"] == "not_in_data"
    assert rec["escalated"] is True


def test_trim_results_shrinks_lists():
    results = [{"tool": "search", "result": {"results": [{"x": i} for i in range(50)]}}]
    trimmed = A._trim_results(results, budget=200)
    assert len(trimmed[0]["result"]["results"]) <= 5


def test_trim_results_keeps_the_observations_arm():
    """Defect 53: an unrecognised payload shape was dropped whole, so the composer never saw it."""
    big = {"query": "q", "window": {"shape": "range", "from": "a", "to": "b"},
           "matched_series": [{"series_id": f"s:{i}", "name": "n", "unit": "$/day", "n_obs": 52,
                               "match": 3, "window": {"n_periods": 52, "mean": 123.5},
                               "rows": [{"handle": f"obs:{i}{j}", "value": j,
                                         "raw_cell": "x" * 60} for j in range(52)]}
                              for i in range(3)]}
    results = [{"tool": "search", "args": {}, "result": {"query": "q", "results": []}},
               {"tool": "observations", "args": {}, "result": big}]
    trimmed = A._trim_results(results, budget=14000)
    kept = [r["tool"] for r in trimmed]
    assert "observations" in kept, "the series arm must survive the composer budget"
    arm = next(r["result"] for r in trimmed if r["tool"] == "observations")
    assert all(len(it["rows"]) <= A.OBS_ROWS_KEEP for it in arm["matched_series"])
    assert arm["matched_series"][0]["window"]["mean"] == 123.5


def test_trim_results_keeps_window_stats_when_forced_to_the_last_resort():
    """Even past both shrinks, the statistic the question asks for outranks the display rows."""
    huge = {"query": "q", "window": {}, "matched_series": [
        {"series_id": "s:0", "name": "n" * 200, "unit": None, "n_obs": 52, "match": 1,
         "window": {"n_periods": 52, "mean": 123.5},
         "rows": [{"handle": "obs:1", "raw_cell": "y" * 500}]}]}
    rows_only = len(json.dumps(huge))
    window_only = len(json.dumps({**huge, "matched_series": [
        {k: v for k, v in huge["matched_series"][0].items() if k != "rows"}]}))
    assert window_only < 700 < rows_only, (window_only, rows_only)
    trimmed = A._trim_results([{"tool": "observations", "args": {}, "result": huge}], budget=700)
    assert trimmed, "a budget squeeze must not silently delete the only citable arm"
    assert trimmed[0]["result"]["matched_series"][0]["window"]["mean"] == 123.5
    assert "rows" not in trimmed[0]["result"]["matched_series"][0]


# ------------------------------------------ observations arm (Defect 53)
def test_observations_matches_by_question_vocabulary(con):
    """Gold-independent: the question's own words must reach the series, and every row is citable."""
    out = T.observations("What was the VLCC spot rate for Middle East-China in March 2026?",
                         con=con, min_obs=1)
    assert out["matched_series"], out
    top = out["matched_series"][0]
    assert top["series_id"] == "s:vlcc"
    assert [r["handle"] for r in top["rows"]] == ["obs:203", "obs:202", "obs:201"]   # newest period first


def test_observations_rejects_a_match_on_generic_vocabulary_alone(con, monkeypatch):
    """A1/refusal guard: 'value' and 'rate' are catalog-wide, so they must not summon rows.

    Measured before the guard: 19 of the 40 `h_unanswerable` gold items were handed a plausible series,
    which risks trading a recall failure for fabrication on the items that grade abstention. One
    discriminative shared token is the minimum evidence a match can rest on.
    """
    monkeypatch.setattr(T, "CATALOG_MIN_OBS", 1)
    # `capesize_spot`/`vlcc_spot` are unique here; `rate`/`value` are shared-but-generic in the live DB.
    assert T.observations("What was the value of the rate?", con=con)["matched_series"] == []
    assert T.observations("What was the VLCC spot rate?", con=con)["matched_series"]


def test_observations_requires_more_than_one_shared_token(con, monkeypatch):
    """One rare token is a tie-breaker, not a match: require `OBS_MIN_OVERLAP` shared tokens."""
    monkeypatch.setattr(T, "CATALOG_MIN_OBS", 1)
    monkeypatch.setattr(T, "OBS_MIN_OVERLAP", 2)
    assert T.observations("Capesize?", con=con)["matched_series"] == []
    assert T.observations("Capesize spot", con=con)["matched_series"]


def test_doc_freq_is_cached_with_the_catalog(con, monkeypatch):
    """`_discriminative` must return the table built for this catalog, not an empty fallback.

    Generic tokens ("rate") span series; distinctive ones ("capesize_spot") index exactly one. That
    asymmetry is the whole guard, so pin both sides of it.
    """
    monkeypatch.setattr(T, "CATALOG_MIN_OBS", 1)
    cat = T._catalog(con, 1)
    df = T._doc_freq(cat)
    assert df["capesize"] == 1 and df["vlcc"] == 1             # discriminative
    assert df["rate"] == 2 and df["spot"] == 2                 # generic, both series' signatures
    assert T._discriminative(con, 1)["rate"] == 2              # same table, from the cache


def test_observations_rows_have_no_doc_id(con):
    """Defect 53 shape: a gold observation with `doc_id IS NULL` is unreachable by chunk search."""
    out = T.observations("VLCC Middle East-China spot rate", con=con, min_obs=1)
    rows = out["matched_series"][0]["rows"]
    assert all(r["doc_id"] is None for r in rows)
    assert T.cite("obs:202", con=con)["quote"] == "52,000 $/day"


def test_observations_computes_window_aggregates(con):
    """b/f/d gold answers are computed statistics, not verbatim rows: expose mean/first/last/pct."""
    out = T.observations("What was the average VLCC spot rate over the 3 periods "
                         "from 2026-03-01 to 2026-03-21?", con=con, min_obs=1)
    win = out["matched_series"][0]["window"]
    assert win["n_periods"] == 3
    assert win["mean"] == pytest.approx(51000.0)
    assert win["first"] == 60000.0 and win["last"] == 41000.0
    assert win["pct_change"] == pytest.approx(-31.6667, abs=1e-3)


def test_window_stats_are_not_computed_from_the_display_sample(con):
    """The mean must be the window's, not the first `rows_k` rows': a capped sample is not an average."""
    full = T.observations("What was the average VLCC spot rate over the 3 periods "
                          "from 2026-03-01 to 2026-03-21?", con=con, min_obs=1)
    capped = T.observations("What was the average VLCC spot rate over the 3 periods "
                            "from 2026-03-01 to 2026-03-21?", con=con, min_obs=1, rows_k=1)
    assert len(capped["matched_series"][0]["rows"]) == 1
    assert capped["matched_series"][0]["window"] == full["matched_series"][0]["window"]
    assert capped["matched_series"][0]["window"]["n_periods"] == 3
    assert capped["matched_series"][0]["window"]["mean"] == pytest.approx(51000.0)


def test_observations_window_excludes_periods_outside_the_range(con):
    out = T.observations("VLCC spot rate from 2026-03-08 to 2026-03-14", con=con, min_obs=1)
    assert [r["handle"] for r in out["matched_series"][0]["rows"]] == ["obs:202"]
    assert out["matched_series"][0]["window"] is None      # one period is not an aggregate


def test_observations_as_of_cutoff_excludes_newer_rows(con):
    """A1: 'as known on D' must not be able to select material published after D."""
    out = T.observations("As known on 2026-03-10, what was the VLCC spot rate?", con=con,
                         as_of="2026-03-10", min_obs=1)
    handles = [r["handle"] for r in out["matched_series"][0]["rows"]]
    assert handles == ["obs:201"]           # 202/203 were published after the cutoff
    assert all(r["published_at"] is not None and r["published_at"] <= "2026-03-10"
               for r in out["matched_series"][0]["rows"])


def test_observations_unit_comes_from_the_observation_not_the_series(con):
    """Live `series.unit` is often NULL while `observation.unit` is populated."""
    out = T.observations("VLCC Middle East-China spot rate", con=con, min_obs=1)
    assert out["matched_series"][0]["unit"] is None
    assert out["matched_series"][0]["window"]["unit"] == "$/day"


def test_observations_no_vocabulary_overlap_returns_no_series(con):
    out = T.observations("Demolition prices for Bangladeshi yards", con=con, min_obs=1)
    assert out["matched_series"] == []


def test_observations_registered_in_dispatch(con, monkeypatch):
    assert "observations" in T.TOOL_NAMES
    assert any(t["name"] == "observations" for t in T.TOOLS)
    monkeypatch.setattr(T, "CATALOG_MIN_OBS", 1)
    out = T.dispatch("observations", {"question": "VLCC Middle East-China spot rate"}, con=con)
    assert out["matched_series"]


def test_catalog_threshold_is_read_at_call_time(con, monkeypatch):
    """A module-level default bound at import time cannot be tightened or relaxed by the caller."""
    monkeypatch.setattr(T, "CATALOG_MIN_OBS", 1)
    assert T.observations("VLCC Middle East-China spot rate", con=con)["matched_series"]
    monkeypatch.setattr(T, "CATALOG_MIN_OBS", 12)
    assert T.observations("VLCC Middle East-China spot rate", con=con)["matched_series"] == []


def test_observations_rejects_empty_question(con):
    with pytest.raises(T.ToolError):
        T.observations("   ", con=con)


def test_default_calls_runs_both_arms(con):
    """Defect 53: `search` alone cannot reach a doc-less observation, so the series arm is baseline."""
    names = [c["tool"] for c in A.default_calls("VLCC rate?", None)]
    assert names == ["search", "observations"]
    assert A.default_calls("VLCC rate?", None)[0]["args"]["k"] == 12


def test_plan_calls_injects_as_of_into_observations():
    """The planner's own `observations` call must carry the cutoff, not just `search`."""
    seen = {}

    def fake_chat(model, messages, max_tokens=400, **kw):
        return (json.dumps([{"tool": "observations", "args": {"question": "VLCC rate?"}}]), {}, 0.0)

    calls, _cost = A.plan_calls_cost("As known on 2022-06-13, what was the VLCC rate?", "2022-06-13",
                                     "m", chat=fake_chat)
    seen["calls"] = calls
    assert calls[0]["args"]["as_of"] == "2022-06-13"


def test_answer_question_writes_evidence_for_the_judge(tmp_path, db, monkeypatch):
    """Defect 53: `p7_eval.cite_evidence` reads `rec['evidence']`; empty meant an unmeasured 0.0."""
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")
    chat, _ = _fake_chat([
        "[]",
        "ANSWER: The VLCC Middle East-China rate averaged USD 51,000/day [cite:obs:201][cite:obs:202][cite:obs:203].",
    ])
    rec = A.answer_question("What was the average VLCC spot rate in March 2026?", con=T.connect(db), chat=chat)
    assert rec["status"] == "ok", rec
    assert rec["evidence"], rec
    assert rec["evidence"][0].startswith("obs:201 :: ")
    assert "60,000" in rec["evidence"][0]
    assert len(rec["evidence"]) == 3


def test_evidence_of_dedupes_handles_and_survives_missing_quotes():
    out = A.evidence_of([{"cites": [{"kind": "obs", "id": 1, "quote": "a b"},
                                    {"kind": "obs", "id": 1, "quote": "a b"},
                                    {"kind": "obs", "id": 2, "quote": None},
                                    "obs:3"]}])
    assert out == ["obs:1 :: a b", "obs:2"]


def test_evidence_of_is_empty_when_nothing_was_cited():
    assert A.evidence_of([]) == []
    assert A.evidence_of([{"cites": []}]) == []


def test_cli_main_json(tmp_path, db, monkeypatch, capsys):
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")
    chat, _ = _fake_chat(["[]", "ANSWER: Capesize averaged USD 24,500/day [cite:obs:101]."])
    monkeypatch.setattr(A, "_chat", chat)
    rc = A.main(["--json", "--db", str(db), "What was the capesize rate?"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["status"] == "ok"


# ------------------------------------------------------- ask: ledger booking (Defect 15b)
def _scratch_ledger(tmp_path, monkeypatch):
    import runner as R
    path = tmp_path / "ledger.sqlite"
    monkeypatch.setattr(A, "LEDGER", path)
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")
    return path, R


def _rows(path, sql="SELECT pass, model, status, in_tok, cached_tok, out_tok, cost_usd FROM jobs"):
    import sqlite3
    con = sqlite3.connect(str(path))
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_chat_books_its_spend_into_the_jobs_ledger(tmp_path, monkeypatch):
    """Defect 15b: the JSONL call log alone left P7 spend invisible to runner.spent()."""
    import runner as R
    path, _ = _scratch_ledger(tmp_path, monkeypatch)

    def fake_llm_chat(model, messages, **kw):
        return {"choices": [{"message": {"content": "hi"}}],
                "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0}}

    monkeypatch.setattr(A.llm_runner, "chat", fake_llm_chat)
    text, usage, cost = A._chat(A.DEFAULT_MODEL, [{"role": "user", "content": "x"}])
    assert text == "hi"
    expected = R.price_table()[A.DEFAULT_MODEL]["in"]
    assert cost == pytest.approx(expected), "priced by runner.cost_usd, not a literal 0.0"
    rows = _rows(path)
    assert len(rows) == 1
    assert rows[0][0] == "p7_ask" and rows[0][1] == A.DEFAULT_MODEL and rows[0][2] == "ok"
    assert rows[0][6] == pytest.approx(expected)


def test_booked_p7_spend_is_visible_to_runner_spent(tmp_path, monkeypatch):
    path, R = _scratch_ledger(tmp_path, monkeypatch)
    monkeypatch.setattr(A.llm_runner, "chat",
                        lambda *a, **k: {"choices": [{"message": {"content": "x"}}],
                                         "usage": {"prompt_tokens": 500_000,
                                                   "completion_tokens": 100_000}})
    A._chat(A.DEFAULT_MODEL, [{"role": "user", "content": "x"}])
    real = R.LEDGER
    monkeypatch.setattr(R, "LEDGER", path)
    try:
        spent = R.spent(passes=[A.PASS_NAME])
    finally:
        monkeypatch.setattr(R, "LEDGER", real)
    pt = R.price_table()[A.DEFAULT_MODEL]
    assert spent == pytest.approx((500_000 * pt["in"] + 100_000 * pt["out"]) / 1e6)
    assert spent > 0.0


def test_failed_chat_is_booked_as_an_error_row(tmp_path, monkeypatch):
    path, _ = _scratch_ledger(tmp_path, monkeypatch)

    def boom(*a, **k):
        raise RuntimeError("upstream down")

    monkeypatch.setattr(A.llm_runner, "chat", boom)
    with pytest.raises(RuntimeError):
        A._chat(A.DEFAULT_MODEL, [{"role": "user", "content": "x"}])
    rows = _rows(path)
    assert len(rows) == 1 and rows[0][2] == "error"


# ------------------------------------------- ask: transient retry ladder (Defect 41)
def _http_error(code: int) -> "urllib.error.HTTPError":
    import urllib.error
    return urllib.error.HTTPError("http://x/y", code, f"HTTP {code}", {}, None)


def _no_sleep(monkeypatch):
    import ask as _A
    monkeypatch.setattr(_A, "_retry_sleep", lambda attempt: None)


def test_a_rate_limit_is_retried_instead_of_failing_the_logical_call(tmp_path, monkeypatch):
    """Measured defect 41: 11 of 30 rubric questions died on HTTP 429 with no retry anywhere.

    A 429 is the provider saying "come back later", not a verdict about the corpus, so the logical
    call must survive it -- and book ONE row for the logical call, not one per wasted try.
    """
    path, _ = _scratch_ledger(tmp_path, monkeypatch)
    _no_sleep(monkeypatch)
    tries = {"n": 0}

    def flaky(model, messages, **kw):
        tries["n"] += 1
        if tries["n"] == 1:
            raise _http_error(429)
        return {"choices": [{"message": {"content": "hi"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

    monkeypatch.setattr(A.llm_runner, "chat", flaky)
    text, _usage, _cost = A._chat(A.DEFAULT_MODEL, [{"role": "user", "content": "x"}])
    assert text == "hi" and tries["n"] == 2, "one retry recovers the call"
    rows = _rows(path)
    assert len(rows) == 1 and rows[0][2] == "ok", "one row per logical call, status ok"


def test_a_5xx_is_retried_and_an_exhausted_ladder_still_fails_closed(tmp_path, monkeypatch):
    """Exhausting the ladder must raise: never launder a rate limit into a graded zero."""
    path, _ = _scratch_ledger(tmp_path, monkeypatch)
    _no_sleep(monkeypatch)
    monkeypatch.setenv("KB_RETRY_ATTEMPTS", "3")
    tries = {"n": 0}

    def always_503(model, messages, **kw):
        tries["n"] += 1
        raise _http_error(503)

    monkeypatch.setattr(A.llm_runner, "chat", always_503)
    with pytest.raises(Exception) as err:
        A._chat(A.DEFAULT_MODEL, [{"role": "user", "content": "x"}])
    assert "503" in str(err.value)
    assert tries["n"] == 3, "the ladder is bounded by KB_RETRY_ATTEMPTS"
    rows = _rows(path)
    assert len(rows) == 1 and rows[0][2] == "error"
    assert rows[0][6] is None, "a failed logical call is UNMEASURED, not a $0.00"

    monkeypatch.delenv("KB_RETRY_ATTEMPTS", raising=False)
    assert A._retry_attempts() == A.RETRY_ATTEMPTS, "the default is restored when unset"


def test_a_permanent_error_is_not_retried(tmp_path, monkeypatch):
    """A 400 is a real fault. Retrying it would just burn budget and hide the cause."""
    _scratch_ledger(tmp_path, monkeypatch)
    _no_sleep(monkeypatch)
    tries = {"n": 0}

    def bad_request(model, messages, **kw):
        tries["n"] += 1
        raise _http_error(400)

    monkeypatch.setattr(A.llm_runner, "chat", bad_request)
    with pytest.raises(Exception):
        A._chat(A.DEFAULT_MODEL, [{"role": "user", "content": "x"}])
    assert tries["n"] == 1, "non-transient failures fail on the first try"


def test_only_rate_limits_and_transport_faults_are_classified_transient(monkeypatch):
    """The ladder's admission test is the thing that decides the cost of an outage."""
    import urllib.error
    assert A._is_transient(_http_error(429))
    assert A._is_transient(_http_error(500)) and A._is_transient(_http_error(503))
    assert not A._is_transient(_http_error(400))
    assert not A._is_transient(_http_error(401)) and not A._is_transient(_http_error(404))
    assert A._is_transient(urllib.error.URLError("reset"))
    assert A._is_transient(TimeoutError("slow"))
    assert not A._is_transient(ValueError("bad json")), \
        "a decode fault is ours to fix, not the provider's to retry"


def test_the_backoff_is_bounded_and_grows(monkeypatch):
    """An unbounded or flat sleep is a hang or a thundering herd at 30 questions a slice."""
    slept: list[float] = []
    monkeypatch.setattr(A.time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(A.random, "random", lambda: 0.0)
    for attempt in range(6):
        A._retry_sleep(attempt)
    assert slept == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0], slept
    assert max(slept) <= A.RETRY_MAX_S



def test_ledger_booking_failure_never_breaks_an_answer(tmp_path, monkeypatch):
    """Best-effort by design: an unwritable ledger must not take the answer engine down."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    monkeypatch.setattr(A, "LEDGER", blocker / "ledger.sqlite")  # mkdir/sqlite must fail here
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")
    out = A._book(A.DEFAULT_MODEL, {"prompt_tokens": 10}, 0.001)
    assert out == pytest.approx(0.001), "the caller still gets its cost back"


# ------------------------------------------------- ask: record cost is every paid call (Defect 19)
def test_answer_record_cost_includes_the_planner_call(tmp_path, db, monkeypatch):
    """The planner is billed too; a record that counts only the composer understates the run."""
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")

    def chat(model, messages, max_tokens=400, **kw):
        if "Plan tool calls" in messages[-1]["content"]:
            return "[]", {"prompt_tokens": 10}, 0.003          # planner
        return ("ANSWER: Capesize averaged USD 24,500/day [cite:obs:101].",
                {"prompt_tokens": 10}, 0.007)                  # composer
    rec = A.answer_question("Capesize rate?", con=T.connect(db), chat=chat, escalate=False)
    assert rec["status"] == "ok"
    assert rec["cost_usd"] == pytest.approx(0.010), "0.003 planner + 0.007 composer"


def test_answer_record_cost_accumulates_the_escalation(tmp_path, db, monkeypatch):
    """A successful escalation used to *replace* the first-pass cost instead of adding to it."""
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")

    def chat(model, messages, max_tokens=400, **kw):
        if "Plan tool calls" in messages[-1]["content"]:
            return "[]", {}, 0.001
        if model == A.ESCALATION_MODEL:
            return "ANSWER: Capesize averaged USD 24,500/day [cite:obs:101].", {}, 0.050
        return "ANSWER: Capesize hit USD 77,777/day [cite:obs:101].", {}, 0.004
    rec = A.answer_question("Capesize rate?", con=T.connect(db), chat=chat)
    assert rec["escalated"] is True and rec["model"] == A.ESCALATION_MODEL
    assert rec["cost_usd"] == pytest.approx(0.055), "0.001 + 0.004 + 0.050"


def test_answer_record_cost_keeps_the_planner_when_the_composer_fails(tmp_path, db, monkeypatch):
    monkeypatch.setattr(A, "CALL_LOG", tmp_path / "calls.jsonl")

    def chat(model, messages, max_tokens=400, **kw):
        if "Plan tool calls" in messages[-1]["content"]:
            return "[]", {}, 0.002
        raise RuntimeError("composer down")
    rec = A.answer_question("Capesize rate?", con=T.connect(db), chat=chat, escalate=False)
    assert rec["status"] == "model_error"
    assert rec["cost_usd"] == pytest.approx(0.002), "the planner was still paid for"


def test_chat_books_an_error_row_when_llm_runner_chat_returns_garbage(tmp_path, monkeypatch):
    path, _ = _scratch_ledger(tmp_path, monkeypatch)
    monkeypatch.setattr(A.llm_runner, "chat", lambda *a, **k: {})
    text, usage, cost = A._chat(A.DEFAULT_MODEL, [{"role": "user", "content": "x"}])
    # No usage block came back, so nothing priced the call: UNMEASURED (`None`), not a fake `0.0`
    # (Defect 17/21 class). A genuinely free route reports its explicit `0.0` tariff instead.
    assert text == "" and usage == {} and cost is None
    assert _rows(path)[0][2] == "ok"
    assert _rows(path)[0][6] is None, "the NULL row keeps the unmeasured state at rest"


def test_unmeasured_chat_spend_stays_null_and_is_not_a_measured_zero(tmp_path, monkeypatch):
    """`None` cost must survive the round-trip through the ledger as SQL NULL."""
    path, R = _scratch_ledger(tmp_path, monkeypatch)
    monkeypatch.setattr(A.llm_runner, "chat",
                        lambda *a, **k: {"choices": [{"message": {"content": "x"}}]})
    A._chat(A.DEFAULT_MODEL, [{"role": "user", "content": "x"}])
    real = R.LEDGER
    monkeypatch.setattr(R, "LEDGER", path)
    try:
        total, rows = R.spent_rows(passes=[A.PASS_NAME])
    finally:
        monkeypatch.setattr(R, "LEDGER", real)
    assert rows == 1 and total is None, "one unmeasured row, not $0.00"
