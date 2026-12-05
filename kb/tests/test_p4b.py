"""Tests for the layer-C contract: kb/extract_schema.py, kb/extract_gates.py, kb/runner.py.

Plan §7.4 rules are code, so they get unit tests: a gate that silently passes everything would
make the P4b bake-off meaningless.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

KB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KB))

import extract_gates as G  # noqa: E402
import extract_schema as S  # noqa: E402
import runner as R  # noqa: E402


def _ext(**kw):
    base = {"no_content": False, "state_facts": [], "events": [], "claims": [], "new_entities": []}
    base.update(kw)
    return json.dumps(base)


def _chunk(known=("E1",), sentences=None, published=None):
    return {"chunk_id": "C1", "known_ids": set(known), "new_names": {},
            "sentences": sentences or [(0, "lead"), (1, "MV Aurora was sold to Nereus Shipping for USD 18.5 M.")],
            "published_at": published}


def test_taxonomy_and_prompt_are_complete():
    routes = S.baltic_routes()
    assert len(routes) == 109
    assert S.PROMPT_VERSION
    # every enum member appears in the static prompt so the model never has to guess
    for t in S.EDGE_TYPES:
        assert t in S.STATIC_PROMPT
    for t in S.EVENT_TYPES:
        assert t in S.STATIC_PROMPT
    for code, _ in routes:
        assert f"\n{code} " in S.STATIC_PROMPT or f"{code} " in S.STATIC_PROMPT


def test_tool_schema_closes_every_object():
    sch = S.tool_schema(["C1", "C2"])
    assert sch["additionalProperties"] is False
    assert sch["properties"]["state_facts"]["items"]["additionalProperties"] is False
    assert sch["properties"]["state_facts"]["items"]["properties"]["chunk"]["enum"] == ["C1", "C2"]
    assert "TIME_CHARTERED_TO" in sch["properties"]["state_facts"]["items"]["properties"]["type"]["enum"]


def test_parse_accepts_valid_and_rejects_bad_enum():
    good = _ext(state_facts=[{"type": "SOLD_TO", "src": "E1", "dst": "N1", "attrs_printed": [],
                              "valid_from_printed": "", "valid_to_printed": "", "chunk": "C1",
                              "sids": [1], "confidence": 0.9}])
    ext, err = S.parse_extraction(good)
    assert err is None and len(ext.state_facts) == 1
    bad = json.loads(good)
    bad["state_facts"][0]["type"] = "SOLD"
    ext, err = S.parse_extraction(json.dumps(bad))
    assert ext is None and err.startswith("schema:")
    assert S.parse_extraction("{not json")[1].startswith("json:")


def test_gate_rule2_caps_quote_at_three_sentences():
    sentences = [(i, f"sentence {i}") for i in range(6)]
    quote, keep = G.quote_for([5, 1, 2, 3, 4, 0], sentences)
    assert keep == [0, 1, 2]
    quote, keep = G.quote_for([1, 99], sentences)
    assert keep == [1] and "sentence 99" not in quote


def test_gate_rule3_drops_number_missing_from_quote():
    ext, _ = S.parse_extraction(_ext(state_facts=[{
        "type": "SOLD_TO", "src": "E1", "dst": "E1", "attrs_printed": [
            {"key": "price", "value_as_printed": "USD 19.5 M"}],
        "valid_from_printed": "", "valid_to_printed": "", "chunk": "C1", "sids": [1], "confidence": 0.9}]))
    res = G.gate_chunk(ext, _chunk())
    assert res["records_ok"] == 0
    assert any(r.startswith("number_not_in_quote") for r in res["records"][0]["reasons"])
    # the literal number is present but only inside a longer number -> still a failure
    assert not G.numbers_ok(["2"], "built in 2025")[0]
    assert G.numbers_ok(["18.5"], "USD 18.5 M")[0]


def test_gate_rule4_requires_resolvable_entities_and_new_entity_evidence():
    ext, _ = S.parse_extraction(_ext(
        state_facts=[{"type": "SOLD_TO", "src": "E1", "dst": "N1", "attrs_printed": [],
                      "valid_from_printed": "", "valid_to_printed": "", "chunk": "C1",
                      "sids": [1], "confidence": 0.9}],
        new_entities=[{"id": "N1", "type": "company", "name": "Nereus Shipping", "chunk": "C1", "sids": [1]}]))
    assert G.gate_chunk(ext, _chunk())["records_ok"] == 1
    # a new entity whose name is nowhere in its own sentences does not resolve
    ext2, _ = S.parse_extraction(_ext(
        state_facts=[{"type": "SOLD_TO", "src": "E1", "dst": "N9", "attrs_printed": [],
                      "valid_from_printed": "", "valid_to_printed": "", "chunk": "C1",
                      "sids": [1], "confidence": 0.9}],
        new_entities=[{"id": "N9", "type": "company", "name": "Ghost Shipping", "chunk": "C1", "sids": [1]}]))
    res = G.gate_chunk(ext2, _chunk())
    assert res["records_ok"] == 0
    assert any(r.startswith("entity_unresolved") for r in res["records"][0]["reasons"])
    # unknown src is unresolved too
    ext3, _ = S.parse_extraction(_ext(state_facts=[{
        "type": "OWNS", "src": "E7", "dst": "E1", "attrs_printed": [], "valid_from_printed": "",
        "valid_to_printed": "", "chunk": "C1", "sids": [1], "confidence": 0.9}]))
    assert G.gate_chunk(ext3, _chunk())["records_ok"] == 0


def test_gate_rule4_records_off_whitelist_attr_keys_as_notes_only():
    # plan §7.4 gates 1-7 never whitelist attribute keys: an unexpected key is a metric/warning,
    # not a drop reason, so recall is not punished for vocabulary the edge type did not enumerate.
    ext, _ = S.parse_extraction(_ext(state_facts=[{
        "type": "OWNS", "src": "E1", "dst": "E1", "attrs_printed": [
            {"key": "price", "value_as_printed": "USD 18.5 M"}],
        "valid_from_printed": "", "valid_to_printed": "", "chunk": "C1", "sids": [1], "confidence": 0.9}]))
    res = G.gate_chunk(ext, _chunk())
    assert res["records_ok"] == 1
    assert not res["records"][0]["dropped"]
    assert res["records"][0].get("attr_notes") == ["price"]


def test_gate_rule5_dates_resolved_by_code_only():
    pub = dt.date(2025, 3, 5)  # a Wednesday
    assert G.resolve_printed("this week", pub)["start"] == "2025-03-03"
    assert G.resolve_printed("last week", pub)["start"] == "2025-02-24"
    assert G.resolve_printed("Q3 2025", None)["end"] == "2025-09-30"
    assert G.resolve_printed("July 2024", None)["start"] == "2024-07-01"
    assert G.resolve_printed("2025-03-01", None)["grain"] == "day"
    assert G.resolve_printed("yesterday", pub)["start"] == "2025-03-04"
    assert G.resolve_printed("5 days ago", pub)["start"] == "2025-02-28"
    assert G.resolve_printed("three days", pub) is None


def test_gate_attaches_resolved_dates_and_counts_chunk_mismatch():
    ext, _ = S.parse_extraction(_ext(state_facts=[{
        "type": "TIME_CHARTERED_TO", "src": "E1", "dst": "E1", "attrs_printed": [
            {"key": "delivery", "value_as_printed": "this week"}],
        "valid_from_printed": "this week", "valid_to_printed": "", "chunk": "C1", "sids": [1],
        "confidence": 0.8}]))
    sentences = [(0, "lead"), (1, "MV Aurora was taken on charter this week at USD 18.5 M.")]
    res = G.gate_chunk(ext, _chunk(sentences=sentences, published=dt.date(2025, 3, 5)))
    assert res["records_ok"] == 1
    assert res["records"][0]["valid_from"]["start"] == "2025-03-03"
    ext2, _ = S.parse_extraction(_ext(state_facts=[{
        "type": "OWNS", "src": "E1", "dst": "E1", "attrs_printed": [], "valid_from_printed": "",
        "valid_to_printed": "", "chunk": "C9", "sids": [1], "confidence": 0.9}]))
    res2 = G.gate_chunk(ext2, _chunk())
    assert res2["records_ok"] == 0 and "chunk_mismatch" in res2["records"][0]["reasons"]


def test_user_prompt_numbers_sentences_and_known_entities():
    doc = {"publisher": "p", "doc_type": "broker_weekly", "published_at": "2025-03-05", "heading": "Dry"}
    blocks = [{"cid": "C1", "sentences": [(0, "lead sentence"), (1, "Aurora sold.")]}]
    known = [{"id": "E1", "type": "vessel", "name": "MV Aurora", "key": "9700001"}]
    p = S.user_prompt(doc, blocks, known)
    assert '[0] lead sentence' in p and 'id="C1"' in p
    assert "E1|vessel|MV Aurora|9700001" in p
    assert "none" in S.user_prompt(doc, blocks, [])


def test_runner_job_key_is_deterministic_and_packing_sensitive():
    a = R.job_key("C1", "v1", "p4b")
    assert a == R.job_key("C1", "v1", "p4b")
    assert a != R.job_key("C1", "v2", "p4b")
    assert len(a) == 32


def test_runner_cost_prefers_measured_cost_then_price_table():
    assert R.cost_usd("deepseek-v4-pro", {"prompt_tokens": 1_000_000, "completion_tokens": 0}) == 1.32
    assert R.cost_usd("deepseek-v4-pro", {"prompt_tokens": 10, "completion_tokens": 10, "cost": 0.5}) == 0.5
    assert R.cost_usd("nvidia/nemotron-3-ultra-550b-a55b", {"prompt_tokens": 10, "completion_tokens": 10}) == 0.0


def test_runner_cost_is_unmeasured_not_zero_when_nothing_prices_the_call():
    """Defect 17/21 class, runner ceiling: silence must never book as a measured zero.

    `deepseek-v4-flash` has an explicit `null` tariff in `kb/config.yaml` (enclave is billed through
    the measured `usage.cost`, not the table), so a call to it with no reported cost is UNMEASURED.
    Booking it as 0.0 understated spend and let the §7.5 pipeline cap drift. A route whose config
    tariff is an explicit 0.0 still reports a measured zero -- the two states stay distinct.
    """
    assert R.cost_usd("deepseek-v4-flash", {"prompt_tokens": 10, "completion_tokens": 10}) is None
    assert R.cost_usd("no-such-model-id", {"prompt_tokens": 10}) is None
    assert R.cost_usd("deepseek-v4-pro", {}) is None
    assert R.cost_usd("deepseek-v4-pro", None) is None
    # A provider-reported number is authoritative even when it is exactly zero.
    assert R.cost_usd("deepseek-v4-pro", {"prompt_tokens": 10, "cost": 0.0}) == 0.0


def test_runner_cost_rejects_an_unreadable_config_tariff(monkeypatch):
    """Defect 23: the *config* arm of the same read, tested with a bare `isinstance`.

    `price_in: true` and `price_out: true` pass `isinstance(x, (int, float))` -- `bool` is an `int`
    in Python -- so the old guard booked a $1/M tariff nobody authored. `float("1" + "0"*400)` is
    `inf` without raising, so a digit-run tariff booked an infinite cost into the ledger. Both are
    unreadable reads and must price as UNMEASURED, through the one shared guard.
    """
    # `price_table()` re-reads the config on every call, so the *reader* is replaced, not the dict.
    base = R.price_table()
    assert R.cost_usd("deepseek-v4-pro", {"prompt_tokens": 1_000_000}) == 1.32  # baseline intact
    for pin, pout, cached in ((True, 0.56, None),
                              (0.28, False, None),
                              (float("nan"), 0.56, None),
                              (float("inf"), 0.56, None),
                              ("1" + "0" * 400, 0.56, None),
                              ("0.28", 0.56, None),
                              (0.28, 0.56, True),
                              (0.28, 0.56, "0.0056")):
        spec = {"in": pin, "out": pout, "cached": cached}
        monkeypatch.setattr(R, "price_table", lambda spec=spec: {"deepseek-v4-pro": spec})
        assert R.cost_usd("deepseek-v4-pro",
                          {"prompt_tokens": 10, "completion_tokens": 10}) is None, (pin, pout, cached)
    # A genuine numeric tariff still prices, so the pin above is not vacuous.
    good = {"in": 0.28, "out": 0.56, "cached": 0.0056}
    monkeypatch.setattr(R, "price_table", lambda: {"deepseek-v4-pro": good})
    assert R.cost_usd("deepseek-v4-pro", {"prompt_tokens": 10, "completion_tokens": 10}) > 0.0
    monkeypatch.setattr(R, "price_table", lambda: base)
    assert R.cost_usd("deepseek-v4-pro", {"prompt_tokens": 1_000_000}) == 1.32


def test_runner_cost_treats_a_present_but_unreadable_usage_value_as_unmeasured(
        monkeypatch):
    """A *present* `usage` value that cannot be read is a broken measurement, not an absent one.

    `float(usage.get("prompt_tokens", 0) or 0)` collapsed both into a zero token count, so a call
    whose provider reported `"prompt_tokens": "many"` (or `true`, or `NaN`) was billed as if it had
    sent no tokens -- an understated spend, the Defect-17 direction. `usage.cost` is treated the same
    way: present-and-unreadable must NOT silently fall through to the config tariff, which would
    report a different, fabricated number for a call the provider did price.
    """
    # Absent key = the documented absent-count convention: contributes 0 tokens, still priced.
    assert R.cost_usd("deepseek-v4-pro", {"prompt_tokens": 1_000_000}) == 1.32
    assert R.cost_usd("deepseek-v4-pro", {"completion_tokens": 0}) == 0.0
    # Present but unreadable token counts: UNMEASURED, never a zero-token bill.
    for bad in (True, "many", float("nan"), float("inf"), [1]):
        assert R.cost_usd("deepseek-v4-pro",
                          {"prompt_tokens": bad, "completion_tokens": 0}) is None
        assert R.cost_usd("deepseek-v4-pro",
                          {"prompt_tokens": 10, "completion_tokens": bad}) is None
        assert R.cost_usd("deepseek-v4-pro",
                          {"prompt_tokens": 10, "cached_tokens": bad}) is None
    # Present but unreadable provider cost: UNMEASURED, and the tariff is not substituted for it.
    # `deepseek-v4-pro` HAS a usable tariff, so a fall-through would return 1.32 here.
    for bad in (True, "0.5", float("nan"), float("inf"), [0.5]):
        assert R.cost_usd("deepseek-v4-pro", {"prompt_tokens": 0, "cost": bad}) is None
    # An explicit null is the absent case, not a failed read: the tariff still prices the call.
    assert R.cost_usd("deepseek-v4-pro", {"prompt_tokens": 1_000_000, "cost": None}) == 1.32
    assert R.cost_usd("deepseek-v4-flash", {"prompt_tokens": 10, "cost": None}) is None


def test_ledger_roundtrip_and_spend_sum(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "LEDGER", tmp_path / "ledger.sqlite")
    # `_SCHEMA_INIT` is a module global that any earlier test has already flipped True against the
    # real ledger, so `init_ledger()` would early-return and this tmp DB would have no `jobs` table
    # ("no such table: jobs" — order-dependent, passes alone). Same guard the sibling ledger tests use.
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)
    con = R.connect()
    job = {"job_key": "k1", "model": "deepseek-v4-pro", "meta": {"chunk": "c1"}}
    R._ledger_lock = R.threading.Lock()
    r = R.Runner("p4b_test", "extraction-v1", cap_usd=1.0)
    r.con = con
    r._record(job, status="ok", in_tok=10, out_tok=5, cost=0.25, model_returned="cyberouter/deepseek-v4-pro")
    row = con.execute("SELECT status, cost_usd, model_returned FROM jobs WHERE job_key='k1'").fetchone()
    assert row == ("ok", 0.25, "cyberouter/deepseek-v4-pro")
    assert R.spent(passes=["p4b_test"], prefix=None) >= 0.0


def test_spent_exact_distinguishes_unmeasured_from_measured_zero(tmp_path, monkeypatch):
    """A pass with no ledger row is UNMEASURED, not free.

    `spent()` collapsed "no matching row" to 0.0 via `SUM` over nothing - the identical value a
    genuine zero produces - so every owner-facing report that rendered it printed the measured-zero
    string for a pass the ledger had never priced. `spent_exact()` keeps the states apart at the
    source; `spent()` stays float-returning for budget arithmetic (Defect 17 class, fifth site).
    """
    monkeypatch.setattr(R, "LEDGER", tmp_path / "ledger.sqlite")
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)
    R._ledger_lock = R.threading.Lock()
    con = R.connect()
    r = R.Runner("p4b_x", "extraction-v1", cap_usd=1.0)
    r.con = con
    # never run at all
    assert R.spent_exact(passes=["p4b_never_ran"]) is None
    assert R.spent_rows(passes=["p4b_never_ran"]) == (None, 0)
    # a real zero-cost booking is a measurement: zero rows is not
    r._record({"job_key": "k0", "model": "m", "meta": {}}, status="ok", in_tok=0, out_tok=0,
              cost=0.0, model_returned="m")
    assert R.spent_exact(passes=["p4b_x"]) == 0.0
    assert R.spent_rows(passes=["p4b_x"]) == (0.0, 1)
    assert R.spent(passes=["p4b_x"]) == 0.0          # arithmetic view unchanged
    # and the absent pass stays absent, not adjacent to a real zero
    assert R.spent(passes=["p4b_absent"]) == 0.0 and R.spent_exact(passes=["p4b_absent"]) is None


def test_spent_exact_reads_the_same_total_as_spent_when_rows_exist(tmp_path, monkeypatch):
    """The split must not change arithmetic for passes that do have rows."""
    monkeypatch.setattr(R, "LEDGER", tmp_path / "ledger.sqlite")
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)
    R._ledger_lock = R.threading.Lock()
    con = R.connect()
    r = R.Runner("p4b_y", "extraction-v1", cap_usd=1.0)
    r.con = con
    for i, c in enumerate((0.25, 1.3e-05, 0.5)):
        r._record({"job_key": f"k{i}", "model": "m", "meta": {}}, status="ok", in_tok=1, out_tok=1,
                  cost=c, model_returned="m")
    exact = R.spent_exact(passes=["p4b_y"])
    assert exact == pytest.approx(0.750013)
    assert R.spent(passes=["p4b_y"]) == pytest.approx(exact)
    assert R.spent_exact() >= exact  # whole-ledger form still works


def test_a_failed_reattempt_cannot_erase_an_already_booked_measured_cost(tmp_path, monkeypatch):
    """Defect 19 (real cost dropped) at the ledger primitive.

    `_record` upserts `ON CONFLICT(job_key)`. Plain `cost_usd=excluded.cost_usd` meant that a
    re-attempt which books no cost (retry exhaustion, HTTP error, fatal) replaced the earlier measured
    cost of that same job with NULL, and `SUM(cost_usd)` then stopped counting spend that really
    happened. Reachable in the planned drain: the scratch raw-dir cleanup removes the cached raw JSON,
    the ledger still says `ok`, so `_one` re-calls the job and a failure wipes the row's cost.
    """
    monkeypatch.setattr(R, "LEDGER", tmp_path / "ledger.sqlite")
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)
    R._ledger_lock = R.threading.Lock()
    con = R.connect()
    r = R.Runner("p4b_keep", "extraction-v1", cap_usd=1.0)
    r.con = con
    job = {"job_key": "k1", "model": "m", "meta": {}}
    r._record(job, status="ok", in_tok=10, out_tok=5, cost=0.25, model_returned="m")
    assert R.spent_exact(passes=["p4b_keep"]) == pytest.approx(0.25)
    # the re-attempt fails and carries no measurement
    r._record(job, status="error", attempts=3, error="HTTP 500")
    assert con.execute("SELECT status, cost_usd FROM jobs WHERE job_key='k1'").fetchone() == \
        ("error", pytest.approx(0.25)), "the measured 0.25 must survive a costless failure"
    assert R.spent_exact(passes=["p4b_keep"]) == pytest.approx(0.25)
    # a later SUCCESSFUL re-call may replace it: that is a fresh measurement, not a loss
    r._record(job, status="ok", in_tok=1, out_tok=1, cost=0.5, model_returned="m")
    assert R.spent_exact(passes=["p4b_keep"]) == pytest.approx(0.5)
    # and a brand-new failed job still books NULL, not 0.0
    r._record({"job_key": "k2", "model": "m", "meta": {}}, status="fatal", error="HTTP 402")
    assert con.execute("SELECT cost_usd FROM jobs WHERE job_key='k2'").fetchone()[0] is None
    # the NULL row is not counted, so the pass total stays exactly the measured 0.5
    assert R.spent_exact(passes=["p4b_keep"]) == pytest.approx(0.5)


def test_runner_stats_cost_goes_unmeasured_when_a_call_cannot_be_priced(tmp_path, monkeypatch):
    """The in-process batch total must not silently omit an unpriced call (Defect 17 class)."""
    monkeypatch.setattr(R, "LEDGER", tmp_path / "ledger.sqlite")
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)
    R._ledger_lock = R.threading.Lock()

    def fake_chat(model, messages, **kw):
        return {"model": model, "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                "usage": {}}

    monkeypatch.setattr(R.LR, "chat", fake_chat)
    monkeypatch.setattr(R.LR, "key_pool_size", lambda *a, **k: 1)
    r = R.Runner("p4b_unpriced", "extraction-v1", cap_usd=100.0, start=2, ceiling=2)
    r.run([{"job_key": "u1", "model": "deepseek-v4-flash", "messages": [], "meta": {}}])
    assert r.stats["cost"] is None, "one unpriced call unmeasures the batch total"
    assert "UNMEASURED" in R.M.fmt_usd(r.stats["cost"])
    assert R.spent_exact(passes=["p4b_unpriced"]) is None, "the row is NULL, not a measured zero"


def test_cached_reenqueue_preserves_the_cached_cost(tmp_path, monkeypatch):
    """The cached path returns the stored cost -- `None` must survive the round trip."""
    monkeypatch.setattr(R, "LEDGER", tmp_path / "ledger.sqlite")
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)
    R._ledger_lock = R.threading.Lock()
    con = R.connect()
    r = R.Runner("p4b_cache", "extraction-v1", cap_usd=1.0)
    r.con = con
    job = {"job_key": "c1", "model": "m", "messages": [], "meta": {}}
    raw = tmp_path / "raw"
    monkeypatch.setattr(R, "RAW", raw)
    r._record(job, status="ok", in_tok=3, out_tok=2, cost=None, model_returned="m")
    raw_path = R.raw_path("p4b_cache", "c1")
    raw_path.write_text(R.json.dumps({"status": "ok", "cost": None, "usage": {"prompt_tokens": 3}}),
                        encoding="utf-8")
    got = r._cached(job)
    assert got is not None and got.get("cost") is None, "an unpriced cached row must not become 0.0"
    assert R.spent_exact(passes=["p4b_cache"]) is None

def test_runner_concurrency_reaches_the_requested_worker_count(tmp_path, monkeypatch):
    """Regression: `asyncio.to_thread` used the loop's default executor, capped at
    min(32, cpu_count + 4) = 12 on the 8-core build box. 16 requested workers therefore measured as
    ~10.6 real in-flight calls and the AMD bulk batch ran at 13.5 ok/min instead of ~22. The runner
    now sizes its own ThreadPoolExecutor to `start`, so the observed ceiling must be >= `start`."""
    import threading
    import time as _time
    monkeypatch.setattr(R, "LEDGER", tmp_path / "ledger.sqlite")
    # `_SCHEMA_INIT` is a module global, already True if an earlier test built the real ledger, so
    # reset it or this tmp ledger never gets its `jobs` table.
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)
    R._ledger_lock = R.threading.Lock()

    lock = threading.Lock()
    live = {"now": 0, "peak": 0}

    def fake_chat(model, messages, **kw):
        with lock:
            live["now"] += 1
            live["peak"] = max(live["peak"], live["now"])
        _time.sleep(0.25)
        with lock:
            live["now"] -= 1
        return {"model": model, "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    monkeypatch.setattr(R.LR, "chat", fake_chat)
    monkeypatch.setattr(R.LR, "key_pool_size", lambda *a, **k: 1)
    r = R.Runner("p4b_conc", "extraction-v1", cap_usd=100.0, start=16, ceiling=16)
    jobs = [{"job_key": f"k{i}", "model": "deepseek-v4-flash", "messages": [],
             "meta": {"chunk": f"c{i}"}} for i in range(16)]
    r.run(jobs)
    assert live["peak"] >= 16, f"only {live['peak']} calls were ever in flight"


def test_no_content_extraction_passes_gate():
    ext, err = S.parse_extraction(_ext(no_content=True))
    assert err is None
    res = G.gate_chunk(ext, _chunk())
    assert res["records_total"] == 0 and res["records_ok"] == 0 and res["no_content"] is True


# --- P4b: gold-sample allocation/selection ---------------------------------------------------
import p4b_gold as GS  # noqa: E402


def _rows(publishers=("P1", "P2"), doc_types=("broker_weekly", "sec_6k"), years=(2023, 2024), per=3):
    rows = []
    n = 0
    for p in publishers:
        for d in doc_types:
            for y in years:
                for i in range(per):
                    n += 1
                    rows.append({"chunk_id": f"c{n:04d}", "doc_id": f"d{n:04d}", "tokens": 300,
                                 "n_ent": 2, "doc_type": d, "publisher": p,
                                 "published_at": dt.date(y, 6, 1), "title": "t", "year": y,
                                 "section_class": "prose", "sec_item": ""})
    return rows


def test_allocate_is_exact_and_proportional_no_floor():
    quota = GS.allocate({"big": 900, "mid": 90, "tiny": 10}, 100)
    assert sum(quota.values()) == 100
    assert quota["big"] == 90 and quota["mid"] == 9 and quota["tiny"] == 1
    # a stratum far below one slot may legitimately get zero (no floor)
    tiny = GS.allocate({"a": 10_000, "b": 1}, 100)
    assert sum(tiny.values()) == 100 and tiny["b"] == 0
    assert GS.allocate({"a": 0, "b": 0}, 10) == {"a": 0, "b": 0}


def test_select_is_deterministic_exact_and_covers_dimensions():
    rows = _rows(publishers=("P1", "P2", "P3"), doc_types=("broker_weekly", "sec_6k", "book"),
                 years=(2019, 2024), per=4)
    a = GS.select(rows, target=20, seed=7)
    b = GS.select(rows, target=20, seed=7)
    assert [p["chunk_id"] for p in a["picks"]] == [p["chunk_id"] for p in b["picks"]]
    assert len({p["chunk_id"] for p in a["picks"]}) == 20
    # every dimension value present in scope survives the trim to `target`
    assert a["coverage"]["publishers"] == ["P1", "P2", "P3"]
    assert a["coverage"]["doc_types"] == ["book", "broker_weekly", "sec_6k"]
    assert a["coverage"]["years"] == ["2019", "2024"]
    assert a["stats"]["strata_used"] <= a["stats"]["strata_total"]


def test_select_keeps_rare_publisher_representative():
    rows = _rows(publishers=("P1", "P2", "P3", "RARE"), per=6)
    rows = [dict(r, chunk_id=r["chunk_id"] + r["publisher"]) for r in rows]
    sel = GS.select(rows, target=16, seed=11)
    assert "RARE" in {p["publisher"] for p in sel["picks"]}
    assert len(sel["picks"]) == 16


# --- P4b: record matching used for the reference set and scoring -----------------------------
import p4b_run as B  # noqa: E402


def _ref_fact(**kw):
    base = {"type": "SOLD_TO", "src": "E1", "dst": "E2", "attrs_printed": [],
            "valid_from_printed": "", "valid_to_printed": "", "chunk": "C1", "sids": [1],
            "confidence": 0.9}
    base.update(kw)
    return S.StateFact(**base)


def test_record_sig_uses_kind_type_and_entities():
    f = _ref_fact()
    assert B.record_sig("state_facts", f) == ("state_facts", "SOLD_TO", frozenset({"E1", "E2"}))
    ev = S.Event(type="market_move", summary="sale of MV Aurora", roles=[
        S.EventRole(entity="E1", role="seller"), S.EventRole(entity="E2", role="buyer")],
        when_printed="June 2024", magnitude_printed="", chunk="C1", sids=[1], confidence=0.8)
    assert B.record_sig("events", ev) == ("events", "market_move", frozenset({"E1", "E2"}))
    cl = S.Claim(kind="forecast", subjects=["E1"], direction="up", horizon_printed="2025",
                 chunk="C1", sids=[1], confidence=0.7)
    assert B.record_sig("claims", cl) == ("claims", "forecast", frozenset({"E1"}))


def test_records_match_requires_type_entity_and_quote_overlap():
    sents = [(0, "intro"), (1, "MV Aurora was sold to Nereus Shipping for USD 18.5 M."),
             (2, "The aurora sale to nereus shipping was completed in June.")]
    a = ("state_facts", "SOLD_TO", frozenset({"E1", "E2"}))
    b = ("state_facts", "SOLD_TO", frozenset({"E1", "E2"}))
    c = ("state_facts", "SOLD", frozenset({"E1", "E2"}))
    d = ("state_facts", "SOLD_TO", frozenset({"E3", "E4"}))
    qa, _ = G.quote_for([1], sents)
    qb, _ = G.quote_for([2], sents)
    assert B.records_match(a, b, qa, qb)
    assert not B.records_match(a, c, qa, qb)
    assert not B.records_match(a, d, qa, qb)


def test_match_lists_greedy_counts():
    sents = [(1, "MV Aurora was sold to Nereus Shipping for USD 18.5 M.")]
    q, _ = G.quote_for([1], sents)
    f1 = ("state_facts", "SOLD_TO", frozenset({"E1", "E2"}))
    f2 = ("state_facts", "SOLD_TO", frozenset({"E1", "E2"}))
    g1 = ("state_facts", "BUILT_BY", frozenset({"E1", "E2"}))
    matched, unmatched = B.match_lists([(f1, q, "state_facts", None), (g1, q, "state_facts", None)],
                                       [(f2, q, "state_facts", None)])
    assert matched == 1 and unmatched == [1]


def test_make_job_is_byte_identical_per_pack_and_mode():
    items = json.loads((GS.OUT / "p4b_items.json").read_text(encoding="utf-8")) \
        if (GS.OUT / "p4b_items.json").exists() else []
    if not items:
        return  # gold sample not built in this checkout
    pack = B.build_packs(items)[0]
    assert len(pack["chunk_ids"]) >= 1 and pack["blocks"]
    j1 = B.make_job("p4b_cand", "deepseek-v4.1-flash", "tools", pack)
    j2 = B.make_job("p4b_cand", "deepseek-v4.1-flash", "tools", pack)
    assert j1["job_key"] == j2["job_key"] and j1["messages"] == j2["messages"]
    j3 = B.make_job("p4b_cand", "deepseek-v4.1-flash", "json_object", pack)
    assert j3["job_key"] != j1["job_key"]
    assert j1["max_tokens"] == 2500 and j1["temperature"] == 0.0
    assert j1["messages"][0]["content"] == S.STATIC_PROMPT + B.JSON_HINT  # Token Lab needs lowercase "json"
    # one call carries every block of the pack, each with its own prompt id
    user = j1["messages"][1]["content"]
    for block in pack["blocks"]:
        assert f'<chunk id="{block["cid"]}">' in user
    assert "<known_entities>" in user


def test_split_gate_maps_packed_records_back_to_real_chunks():
    items = json.loads((GS.OUT / "p4b_items.json").read_text(encoding="utf-8")) \
        if (GS.OUT / "p4b_items.json").exists() else []
    if not items:
        return
    packs = B.build_packs(items)
    pack = next((p for p in packs if len(p["chunk_ids"]) >= 2), None)
    if pack is None:
        return
    g = {"records": [{"kind": "events", "index": 0, "quote": "", "dropped": False,
                      "chunk": "c2", "sids": [1]},
                     {"kind": "state_facts", "index": 0, "quote": "", "dropped": True,
                      "chunk": "c1", "sids": [1]}],
         "kept": {"state_facts": [], "events": [], "claims": []}, "new_entities_ok": {},
         "no_content": False}
    per = B.split_gate(g, pack)
    assert set(per) == set(pack["chunk_ids"])
    assert per[pack["chunk_ids"][1]]["records_ok"] == 1
    assert per[pack["chunk_ids"][0]]["records_ok"] == 0

# --- P4b gate report: the numbers in kb/reports/p4b.json are what C1 and the daily summary read,
# --- so they are asserted here rather than only described in prose.
def _p4b_report():
    import json as _json
    p = KB / "reports" / "p4b.json"
    return _json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def test_p4b_report_gate_results_all_pass():
    d = _p4b_report()
    if d is None:
        return
    gr = d["gate_results"]
    assert gr["all_pass"] is True
    for k, v in gr.items():
        if isinstance(v, dict):
            assert v["pass"] is True, k
            if k != "chosen_bulk_f1_within_best":
                assert v["measured"] >= v["required"], k
            else:
                assert v["measured"] <= v["required"], k


def test_p4b_selected_model_meets_selection_rule():
    d = _p4b_report()
    if d is None:
        return
    sel = d["selected"]
    assert sel, "P4b must select a bulk extractor"
    assert sel["precision"] >= 0.92
    assert sel["call_success_rate"] >= 0.95
    assert sel["record_drop_rate"] <= 0.30          # plan §7.4 escalation bound
    cands = [r for r in d["models"].values() if r.get("role") == "candidate"]
    best = max(r["f1"] for r in cands)
    assert best - sel["f1"] <= 0.03 + 1e-9
    assert sel["projected_full_scope_usd"] <= d["spend"]["p4c_allowance_usd"] + 1e-9


def test_p4b_feasibility_arithmetic_is_consistent():
    d = _p4b_report()
    if d is None:
        return
    fe = d["p4c_feasibility"]
    sel = d["selected"]
    depth = d["gold"]["mean_pack_depth"]
    assert fe["calls_at_gold_pack_depth"] == round(86607 / depth)
    assert fe["out_tokens_full_scope"] == round(
        fe["calls_at_gold_pack_depth"] * sel["out_tok_per_call"])
    mix = fe.get("mixed_pool_one_day")
    if mix:
        assert abs(mix["paid_chunk_share"]
                   - mix["paid_calls"] / fe["calls_at_gold_pack_depth"]) < 1e-4
        cheap = fe["paid_overflow"][mix["paid_overflow_model"]]
        assert abs(mix["paid_cost_usd"]
                   - mix["paid_chunk_share"] * cheap["projected_full_scope_usd"]) <= 0.02


def test_p4b_precision_ci_brackets_point_estimate():
    d = _p4b_report()
    if d is None:
        return
    for m, r in d["models"].items():
        lo, hi = r["precision_ci95"]
        assert lo <= r["precision"] <= hi, m
        assert r["precision_judged_n"] > 0, m


def test_p4b_report_seed_matches_gates_seed():
    d = _p4b_report()
    if d is None:
        return
    import p4b_run as B
    assert d["phase"] == "P4B"
    assert d["sample_seed"] == B.seed_for("P4B")


def test_pipeline_cap_is_read_from_config_and_unmeasured_when_it_cannot_be(monkeypatch, tmp_path):
    """The cap was a module literal `PIPELINE_CAP = 82.0` duplicating `budget.pipeline_cap_usd`.

    A duplicate of an authored money value can silently drift from the authored one, and a *hardcoded*
    duplicate can never be unmeasured: when the config read fails the old literal kept answering `$82`,
    which is the "fabricated measurement" shape this sweep removes (Defect 17 class, Lesson 69).
    """
    assert B.pipeline_cap() == 82.0  # the committed `budget.pipeline_cap_usd`
    assert not hasattr(B, "PIPELINE_CAP")  # the duplicate is gone, so it cannot drift back

    bad = tmp_path / "config.yaml"
    bad.write_text("budget: {pipeline_cap_usd: null}\n", encoding="utf-8")
    monkeypatch.setattr(B, "CONFIG", bad)
    assert B.pipeline_cap() is None                    # config prices the cap as unknown
    assert B.cap_arg(None) is None                     # -> the headroom is unmeasured too
    bad.write_text("budget: {pipeline_cap_usd: true}\n", encoding="utf-8")
    assert B.pipeline_cap() is None                    # `bool` is an `int` in Python; not a price
    monkeypatch.setattr(B, "CONFIG", tmp_path / "absent.yaml")
    assert B.pipeline_cap() is None                    # unreadable file


def test_cap_arg_prefers_the_operator_cap_and_never_clamps_an_unmeasured_read(monkeypatch):
    """An operator `--cap` is authoritative even when the ledger cannot be read.

    The old fallback `max(0.0, B.PIPELINE_CAP - R.spent())` turned a failed read into "budget
    exhausted": `max(0.0, ...)` both hides the failure and answers with the measured-zero string. A
    `None` cap makes `Runner` refuse to start instead, and must never be coerced with `or 0.0`.
    """
    assert B.cap_arg(3.5) == 3.5                       # explicit wins, no ledger read needed
    monkeypatch.setattr(B, "pipeline_cap", lambda: 82.0)
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: 10.0)
    assert B.cap_arg(None) == 72.0                     # measured headroom
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: 0.0)
    assert B.cap_arg(None) == 82.0                     # measured zero spend is a real measurement
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: None)
    assert B.cap_arg(None) is None                     # sumless ledger -> unmeasured, not $82
    monkeypatch.setattr(B, "pipeline_cap", lambda: None)
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: 10.0)
    assert B.cap_arg(None) is None                     # unreadable config -> unmeasured
    assert B.cap_arg(0.0) == 0.0                       # `0.0` stays a deliberate operator choice


# --- money tri-state in the P4b scoring / selection block ------------------------------------

def _row(model, *, f1=0.90, projected=5.0, per_chunk=None, cost=None, out_tok=100.0, precision=0.95):
    """One `score_model` row with the money fields under test left explicit."""
    return {"model": model, "precision": precision, "recall": 0.90, "f1": f1,
            "call_success_rate": 1.0, "record_drop_rate": 0.0,
            "cost_usd": cost, "cost_per_chunk_usd": per_chunk,
            "projected_full_scope_usd": projected, "out_tok_per_call": out_tok,
            "calls": 1, "clean_calls": 1}


def _score_harness(monkeypatch, tmp_path, rows, *, allowance=31.25, pipe_cap=82.0, spent_now=10.0,
                   ref_ledger=None):
    """Drive `B.cmd_score` over a synthetic model table, then read back the written report.

    The selection block is pure arithmetic over `score_model` rows, so the money tri-state can be
    pinned here without a ledger, models or raw responses.
    """
    import p4b_run as B
    item = {"chunk_id": "C1", "known": [], "sentences": [(0, "lead")]}
    monkeypatch.setattr(B, "load_items", lambda: [item])
    monkeypatch.setattr(B, "build_reference", lambda items, adj=None, refs=None: {})
    monkeypatch.setattr(B, "evaluate", lambda pass_name, model, items_: {
        "model": model, "chunks": {"C1": {"records": []}}, "supplement_chunks": 0,
        "records_total": 0, "records_ok": 0, "calls": 1, "clean_calls": 1, "schema_fail": 0,
        "blank": 0, "chunks_with_drop": 0, "chunks_with_records": 1, "reasons": {}, "errors": {},
        "latency_ms": [], "in_tok": 0, "out_tok": 0, "cached_tok": 0})
    monkeypatch.setattr(B, "ledger_cost", lambda pass_name, model: (ref_ledger or {}).get(model))
    monkeypatch.setattr(B, "score_model", lambda items_, ev, reference, cand_adj=None: dict(rows[ev["model"]]))
    monkeypatch.setattr(B, "p4c_allowance", lambda: allowance)
    monkeypatch.setattr(B, "pipeline_cap", lambda: pipe_cap)
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: spent_now)
    monkeypatch.setattr(B, "provider_of", lambda m: {"id": "nim"})
    monkeypatch.setattr(B, "load_modes", lambda: {})
    monkeypatch.setattr(B, "write_md", lambda *a, **k: None)
    monkeypatch.setattr(B, "REFERENCE_MODELS", ["r1", "r2"])
    monkeypatch.setattr(B, "CANDIDATES", [m for m in rows if m not in ("r1", "r2")])
    monkeypatch.setattr(B, "STATE", tmp_path)
    monkeypatch.setattr(B, "GOLD", tmp_path)
    monkeypatch.setattr(B, "REPORTS", tmp_path)
    monkeypatch.setattr(B, "KB", tmp_path)
    monkeypatch.setattr(B, "_EV_COST", {})
    assert B.cmd_score() == 0
    return json.loads((tmp_path / "p4b.json").read_text(encoding="utf-8"))


def test_a_measured_zero_remaining_cap_still_fits_a_zero_projection(monkeypatch, tmp_path):
    """`or 1e9` inverted `fits_remaining_pipeline_cap`: a measured `$0.00` projection read as "no fit".

    `projected_full_scope_usd == 0.0` is a *measurement* (a free transport), and `remaining == 0.0` is
    the operator's cap exactly met. `0.0 <= 0.0` is True; only `None` — unmeasured — is genuinely
    unknown, and it must read False rather than "too expensive" (Defect 17/21 class, Lesson 69).
    """
    out = _score_harness(monkeypatch, tmp_path,
                         {"r1": _row("r1"), "r2": _row("r2"),
                          "A": _row("A", f1=0.92, projected=0.0, per_chunk=0.0),
                          "B": _row("B", f1=0.90, projected=0.0, per_chunk=0.0)},
                         pipe_cap=10.0, spent_now=10.0)
    fe = out["p4c_feasibility"]
    assert fe["remaining_pipeline_usd"] == 0.0                      # measured zero, not None
    assert fe["chosen_model"] == "A"                                # tie -> higher F1, not cheaper-read
    assert fe["paid_overflow"]["B"]["projected_full_scope_usd"] == 0.0
    assert fe["paid_overflow"]["B"]["fits_remaining_pipeline_cap"] is True
    mix = fe["mixed_pool_one_day"]
    assert mix["paid_cost_usd"] == 0.0                              # measured zero stays a zero
    assert mix["total_with_spent_usd"] == 10.0
    assert mix["fits_pipeline_cap"] is True                         # 10.0 <= cap exactly


def test_an_unreadable_pipeline_cap_makes_every_fit_test_false_not_true(monkeypatch, tmp_path):
    """A cap that cannot be read makes the remainder unmeasured, so no model can be reported as fitting.

    The old `or 1e9` default made unmeasured read as "enormous budget"; the old `max(0.0, ...)` made it
    read as "exhausted". Both are fabricated measurements of a value nobody read (Defect 17 class).
    """
    out = _score_harness(monkeypatch, tmp_path,
                         {"r1": _row("r1"), "r2": _row("r2"),
                          "A": _row("A", f1=0.92, projected=0.0, per_chunk=0.0),
                          "B": _row("B", f1=0.90, projected=0.0, per_chunk=0.0)},
                         pipe_cap=None, spent_now=10.0)
    fe = out["p4c_feasibility"]
    assert fe["pipeline_cap_usd"] is None
    assert fe["remaining_pipeline_usd"] is None
    assert fe["paid_overflow"]["B"]["fits_remaining_pipeline_cap"] is False
    # No overflow pool can be priced without a readable cap, so the mixed pool is not claimed at all.
    assert fe["mixed_pool_one_day"] is None
    assert fe["spent_usd"] == 10.0                                  # the ledger read still stands


def test_an_unreadable_ledger_keeps_spent_and_total_unmeasured(monkeypatch, tmp_path):
    """No ledger sum -> every spend field reads `None`; nothing is coerced to a measured `$0.0000`."""
    out = _score_harness(monkeypatch, tmp_path,
                         {"r1": _row("r1"), "r2": _row("r2"),
                          "A": _row("A", f1=0.92, projected=0.0, per_chunk=0.0),
                          "B": _row("B", f1=0.90, projected=0.0, per_chunk=0.0)},
                         pipe_cap=82.0, spent_now=None)
    fe = out["p4c_feasibility"]
    assert fe["spent_usd"] is None
    assert fe["remaining_pipeline_usd"] is None
    assert fe["paid_overflow"]["B"]["fits_remaining_pipeline_cap"] is False
    # the remainder is unmeasured for the same reason, so the mixed pool cannot be priced either
    assert fe["mixed_pool_one_day"] is None
    assert out["spend"]["pipeline_spent_before_p4b_usd"] is None
    assert out["spend"]["total_usd"] is None
    assert out["spend"]["unmeasured_passes"]                     # the unmeasured passes are named
    assert out["spend"]["adjudication_usd"] is None


def test_a_model_with_an_unmeasured_projection_is_never_the_cheap_choice(monkeypatch, tmp_path):
    """Affordability needs a measured projection: `None` is unknown, so it cannot win a `min` on cost.

    Coercing an absent projection to `0.0` (the old `.get(model, 0.0)` shape) would make the model with
    no ledger row the cheapest and preselect an unpriced extractor for the full P4c scope.
    """
    out = _score_harness(monkeypatch, tmp_path,
                         {"r1": _row("r1"), "r2": _row("r2"),
                          "A": _row("A", f1=0.92, projected=None, per_chunk=None),
                          "B": _row("B", f1=0.90, projected=5.0, per_chunk=0.05)})
    assert out["models"]["A"]["projected_full_scope_usd"] is None
    assert out["selected"]["model"] == "B"                          # the only *measured* projection
    assert out["selected"]["projected_full_scope_usd"] == 5.0
    assert out["selected"]["within_p4c_allowance"] is True
    assert "A" not in out["p4c_feasibility"]["paid_overflow"]       # unmeasured not offered as overflow
    assert set(out["p4c_feasibility"]["paid_overflow"]) == set()


def test_nothing_is_selected_and_no_feasibility_is_claimed_when_every_projection_is_unmeasured(
        monkeypatch, tmp_path):
    """All-unmeasured projections -> no choice, no feasibility block, and the gate does not pass."""
    out = _score_harness(monkeypatch, tmp_path,
                         {"r1": _row("r1"), "r2": _row("r2"),
                          "A": _row("A", f1=0.92, projected=None, per_chunk=None),
                          "B": _row("B", f1=0.90, projected=None, per_chunk=None)})
    assert out["selected"] is None
    assert out["p4c_feasibility"] is None
    gr = out["gate_results"]
    assert gr["chosen_bulk_precision"]["measured"] is None
    assert gr["chosen_bulk_precision"]["pass"] is False
    assert gr["chosen_bulk_gate_pass_rate"]["measured"] is None
    assert gr["all_pass"] is False


# --- runner: an unreadable budget must not start work ----------------------------------------

def _frozen_runner(monkeypatch, R, *, cap_usd=5.0):
    """A `Runner` with no ledger/config/lock dependencies — only the cap arithmetic under test."""
    monkeypatch.setattr(R, "connect", lambda: None)
    monkeypatch.setattr(R, "price_table", lambda: {})
    return R.Runner("p4b_cand", "v1", cap_usd=cap_usd)


def test_budget_left_is_unmeasured_when_the_pipeline_cap_cannot_be_read(monkeypatch):
    import runner as R
    monkeypatch.setattr(R, "pipeline_cap", lambda: None)
    monkeypatch.setattr(R, "spent", lambda *a, **k: 0.0)
    r = _frozen_runner(monkeypatch, R)
    assert r.pipeline_cap is None
    assert r.budget_left() is None          # not `min(5.0, -inf)`, and not a fabricated `0.0`


def test_run_launches_no_worker_against_an_unreadable_pipeline_cap(monkeypatch):
    """`None` headroom -> refuse before any queue/executor/coroutine exists.

    `(self.budget_left() or 0.0) <= 0` would read the unmeasured budget as an exhausted one, and a
    fabricated `0.0` here starts a pass whose spend nobody can price (Defect 17 class).
    """
    import runner as R
    monkeypatch.setattr(R, "pipeline_cap", lambda: None)
    monkeypatch.setattr(R, "spent", lambda *a, **k: 0.0)
    r = _frozen_runner(monkeypatch, R)

    class _Boom:
        def __init__(self, *a, **k):
            raise AssertionError("a worker pool was built against an unmeasured cap")

    msgs = []
    monkeypatch.setattr(R.concurrent.futures, "ThreadPoolExecutor", _Boom)
    monkeypatch.setattr(R, "asyncio", object())   # touched only if `run` reaches `asyncio.run`
    monkeypatch.setattr(R, "log", msgs.append)
    assert r.budget_left() is None
    assert r.run([{"model": "m", "job_key": "k", "messages": [], "extra_body": {}}]) == {}
    assert r.stats["calls"] == 0
    assert any("pipeline cap unreadable" in m for m in msgs)


def test_run_launches_no_worker_when_a_measured_budget_is_exhausted(monkeypatch):
    """The measured-zero branch stays separate and still refuses, with its own message."""
    import runner as R
    monkeypatch.setattr(R, "pipeline_cap", lambda: 10.0)
    monkeypatch.setattr(R, "spent", lambda *a, **k: 10.0)
    r = _frozen_runner(monkeypatch, R, cap_usd=10.0)

    class _Boom:
        def __init__(self, *a, **k):
            raise AssertionError("a worker pool was built against an exhausted budget")

    msgs = []
    monkeypatch.setattr(R.concurrent.futures, "ThreadPoolExecutor", _Boom)
    monkeypatch.setattr(R, "asyncio", object())
    monkeypatch.setattr(R, "log", msgs.append)
    assert r.budget_left() == 0.0           # measured zero: a real measurement, not None
    assert r.run([{"model": "m", "job_key": "k", "messages": [], "extra_body": {}}]) == {}
    assert r.stats["calls"] == 0
    assert any("budget already exhausted" in m for m in msgs)


# --- p4b_run: spend fields survive an unmeasured ledger ---------------------------------------

def _fake_runner(stats=None):
    class _Fake:
        def __init__(self):
            self.stats = {"calls": 0, "ok": 1, "cached": 0, "errors": 0, "retries": 0,
                          "cost": 0.0, "in_tok": 10, "out_tok": 20, "cached_tok": 0}
            self.stats.update(stats or {})

        def run(self, jobs):
            return {}
    return _Fake()


def test_run_extraction_keeps_an_unmeasured_spend_unmeasured(monkeypatch):
    """The pass delta and the pass total are `None` when neither ledger read landed."""
    import p4b_run as B
    item = {"chunk_id": "C1", "known": [], "sentences": [(0, "lead")]}
    monkeypatch.setattr(B, "load_items", lambda: [item])
    monkeypatch.setattr(B, "build_packs", lambda items: [{"key": "p1", "chunk_ids": ["C1"]}])
    monkeypatch.setattr(B, "load_modes", lambda: {"m1": "enabled"})
    monkeypatch.setattr(B, "make_job", lambda pass_name, model, mode, pack: {"model": model, "job_key": "k"})
    monkeypatch.setattr(B, "runner_for", lambda pass_name, model, cap: _fake_runner())
    monkeypatch.setattr(B, "load_result", lambda pass_name, job: None)
    reads = [None, None, None]
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: reads.pop(0))
    msgs = []
    monkeypatch.setattr(B, "log", msgs.append)
    meta = B.run_extraction("p4b_cand", ["m1"], 1.0)
    assert meta["models"]["m1"]["cost_usd"] is None
    assert meta["cost"] is None
    assert any("spend=UNMEASURED" in m for m in msgs)


def test_run_extraction_reports_a_measured_zero_spend_as_zero(monkeypatch):
    """A readable ledger that booked nothing is a measurement: `0.0`, rendered `$0.0000`."""
    import p4b_run as B
    item = {"chunk_id": "C1", "known": [], "sentences": [(0, "lead")]}
    monkeypatch.setattr(B, "load_items", lambda: [item])
    monkeypatch.setattr(B, "build_packs", lambda items: [{"key": "p1", "chunk_ids": ["C1"]}])
    monkeypatch.setattr(B, "load_modes", lambda: {"m1": "enabled"})
    monkeypatch.setattr(B, "make_job", lambda pass_name, model, mode, pack: {"model": model, "job_key": "k"})
    monkeypatch.setattr(B, "runner_for", lambda pass_name, model, cap: _fake_runner())
    monkeypatch.setattr(B, "load_result", lambda pass_name, job: None)
    reads = [0.0, 0.0, 0.0]
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: reads.pop(0))
    msgs = []
    monkeypatch.setattr(B, "log", msgs.append)
    meta = B.run_extraction("p4b_cand", ["m1"], 1.0)
    assert meta["models"]["m1"]["cost_usd"] == 0.0
    assert meta["cost"] == 0.0
    assert any("spend=$0.0000" in m for m in msgs)


def test_cmd_supplement_books_an_unmeasured_cost_as_null(monkeypatch, tmp_path, capsys):
    """`cost_usd` is written as JSON null, not `0.0`, when the ledger sum is unavailable."""
    import p4b_run as B
    monkeypatch.setattr(B, "load_items", lambda: [{"chunk_id": "C1"}])
    monkeypatch.setattr(B, "missing_for_model", lambda pass_name, model, items: [])
    monkeypatch.setattr(B, "supplement_reference", lambda model, missing, cap, *a: 0)
    monkeypatch.setattr(B, "STATE", tmp_path)
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: None)
    assert B.cmd_supplement(["m1"]) == 0
    captured = capsys.readouterr().out
    printed = json.loads(captured[captured.index("{"):])     # the payload follows the log lines
    on_disk = json.loads((tmp_path / "supplement.json").read_text(encoding="utf-8"))
    assert printed["cost_usd"] is None
    assert on_disk["cost_usd"] is None
    assert json.dumps(on_disk).count("0.0") == 0


def test_cmd_fill_candidates_books_an_unmeasured_cost_as_null(monkeypatch, tmp_path, capsys):
    import p4b_run as B
    monkeypatch.setattr(B, "load_items", lambda: [{"chunk_id": "C1"}])
    monkeypatch.setattr(B, "missing_for_model", lambda pass_name, model, items: [])
    monkeypatch.setattr(B, "supplement_reference", lambda model, missing, cap, *a: 0)
    monkeypatch.setattr(B, "STATE", tmp_path)
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: None)
    assert B.cmd_fill_candidates(["m1"]) == 0
    captured = capsys.readouterr().out
    printed = json.loads(captured[captured.index("{"):])
    on_disk = json.loads((tmp_path / "candidates_fill.json").read_text(encoding="utf-8"))
    assert printed["cost_usd"] is None
    assert on_disk["cost_usd"] is None


def test_cmd_adjudicate_books_an_unmeasured_cost_as_null(monkeypatch, tmp_path, capsys):
    """With no adjudication work and an unreadable ledger the payload cost is null and logged UNMEASURED."""
    import p4b_run as B
    monkeypatch.setattr(B, "load_items", lambda: [{"chunk_id": "C1", "known": [], "sentences": [(0, "lead")]}])
    monkeypatch.setattr(B, "evaluate", lambda pass_name, model, items: {"model": model, "chunks": {}})
    monkeypatch.setattr(B, "STATE", tmp_path)
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: None)
    assert B.cmd_adjudicate() == 0
    out = capsys.readouterr().out
    on_disk = json.loads((tmp_path / "adjudication.json").read_text(encoding="utf-8"))
    assert on_disk["cost_usd"] is None
    assert on_disk["candidate_items"] == []
    assert "spend=UNMEASURED" in out


def test_supplement_reference_logs_an_unmeasured_fill_spend_as_unmeasured(monkeypatch):
    """The per-fill log line is the only spend output here: it must render `UNMEASURED`, not `$0.0000`."""
    import p4b_run as B
    item = {"chunk_id": "C1", "known": [], "sentences": [(0, "lead")]}
    monkeypatch.setattr(B, "load_items", lambda: [item])
    monkeypatch.setattr(B, "load_modes", lambda: {"m1": "enabled"})
    monkeypatch.setattr(B, "make_single_job", lambda pass_name, model, mode, it: {"model": model, "job_key": "k"})
    monkeypatch.setattr(B, "runner_for", lambda pass_name, model, cap: _fake_runner())
    monkeypatch.setattr(B, "gate_single", lambda pass_name, model, it: {"kept": {}})
    reads = [None, None]
    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: reads.pop(0))
    msgs = []
    monkeypatch.setattr(B, "log", msgs.append)
    assert B.supplement_reference("m1", ["C1"], 1.0) == 1
    assert any("spend=UNMEASURED" in m for m in msgs)

    monkeypatch.setattr(B.R, "spent_exact", lambda *a, **k: 0.0)
    msgs.clear()
    assert B.supplement_reference("m1", ["C1"], 1.0) == 1
    assert any("spend=$0.0000" in m for m in msgs)


def test_parse_extraction_maps_json_mode_records_list():
    """json_object answers often use one flat `records` list; it must not parse as an empty extraction."""
    raw = json.dumps({"record_extraction": {"no_content": False, "records": [
        {"type": "state_fact", "edge": "FIXED", "src": "E1", "dst": "E2", "sids": [1], "chunk": "c1",
         "attrs_printed": [{"key": "rate", "value_as_printed": "$12,500"}]},
        {"type": "claim", "kind": "forecast", "direction": "up", "sids": [2], "chunk": "c1"},
        {"type": "event", "event_type": "weather", "summary": "fog at Qingdao", "sids": [3]},
        {"type": "state_fact", "edge": "NOT_AN_EDGE", "src": "E1", "dst": "E2", "sids": [1], "chunk": "c1"}]}})
    ext, err = S.parse_extraction(raw)
    assert err is None
    assert len(ext.state_facts) == 1 and ext.state_facts[0].type == "FIXED"
    assert len(ext.claims) == 1 and ext.claims[0].confidence == 0.5
    assert ext.events == []  # no chunk and no single-chunk default: dropped, never guessed
    ext2, _ = S.parse_extraction(raw, default_chunk="c1")
    assert len(ext2.events) == 1 and ext2.events[0].chunk == "c1"
