"""Tests for P6 (time-tree summaries). Pure functions + fixture-DB integration, no network."""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "kb"))

import p6_summary as P  # noqa: E402


# ------------------------------------------------------------------ fixture DB
def make_db(path: Path) -> Path:
    con = duckdb.connect(str(path))
    con.execute("""CREATE TABLE document(doc_id VARCHAR PRIMARY KEY, path VARCHAR, publisher_id VARCHAR,
                   doc_type VARCHAR, published_at DATE NOT NULL)""")
    con.execute("""CREATE TABLE chunk(chunk_id VARCHAR PRIMARY KEY, doc_id VARCHAR, section_id VARCHAR,
                   ord INTEGER, kind VARCHAR, context_prefix VARCHAR, body VARCHAR, tokens INTEGER,
                   sha256 VARCHAR, norm_sha VARCHAR, is_duplicate_of VARCHAR, entity_ids VARCHAR[],
                   vec_row BIGINT, extract BOOLEAN)""")
    con.execute("""CREATE TABLE series(series_id VARCHAR PRIMARY KEY, name VARCHAR, unit VARCHAR,
                   currency VARCHAR, basis VARCHAR, frequency VARCHAR, entity_ids VARCHAR[],
                   source_csv VARCHAR, definition JSON)""")
    con.execute("""CREATE TABLE observation(obs_id BIGINT PRIMARY KEY, series_id VARCHAR,
                   period_from DATE, period_to DATE, value DOUBLE, unit VARCHAR, raw_cell VARCHAR,
                   doc_id VARCHAR, table_ord INTEGER, row_ord INTEGER, col_ord INTEGER,
                   published_at DATE, ingested_at TIMESTAMP, method VARCHAR, provenance VARCHAR,
                   supersedes BIGINT)""")
    con.execute("""CREATE TABLE event(event_id VARCHAR PRIMARY KEY, type VARCHAR, summary VARCHAR,
                   occurred_from DATE, occurred_to DATE, published_at DATE, location VARCHAR,
                   magnitude_printed VARCHAR, doc_id VARCHAR, chunk_id VARCHAR, sids INTEGER[],
                   quote VARCHAR, extractor VARCHAR, confidence DOUBLE)""")
    con.execute("""CREATE TABLE claim(claim_id VARCHAR PRIMARY KEY, kind VARCHAR, subject_ids VARCHAR[],
                   text_printed VARCHAR, horizon VARCHAR, direction VARCHAR, published_at DATE,
                   doc_id VARCHAR, chunk_id VARCHAR, sids INTEGER[], quote VARCHAR, extractor VARCHAR,
                   confidence DOUBLE)""")

    con.execute("INSERT INTO document VALUES ('d1','corpus/broker/w1.pdf','p1','broker_weekly',DATE '2026-03-06')")
    con.execute("INSERT INTO document VALUES ('d2','corpus/broker/w2.pdf','p1','broker_weekly',DATE '2026-04-10')")
    con.execute("""INSERT INTO chunk VALUES ('c1','d1','s1',0,'prose','',
                   'Capesize spot averaged USD 24,500/day this week. Panamax softened.',40,'x','x',NULL,NULL,NULL,TRUE)""")
    con.execute("""INSERT INTO chunk VALUES ('c2','d2','s1',0,'prose','',
                   'VLCC rates rose to USD 51,000/day on the Middle East route.',30,'y','y',NULL,NULL,NULL,TRUE)""")
    con.execute("""INSERT INTO chunk VALUES ('c3','d1','s2',0,'prose','',
                   'The corner shop sold nothing and iron ore stayed flat.',20,'z','z',NULL,NULL,NULL,TRUE)""")
    con.execute("""INSERT INTO series VALUES ('s:cape','capesize_spot::rate | Capesize','usd/day',NULL,NULL,
                   'weekly',NULL,'bancosta_freight_rates_series','{}')""")
    con.execute("""INSERT INTO series VALUES ('s:vlcc','vlcc_spot::rate | VLCC','usd/day',NULL,NULL,
                   'weekly',NULL,'gibson_tanker_spot_series','{}')""")
    con.execute("""INSERT INTO series VALUES ('s:grain','grain_index::value | Corn','usd/bu',NULL,NULL,
                   'weekly',NULL,'bancosta_commodities_series','{}')""")
    con.execute("""INSERT INTO observation VALUES (101,'s:cape',DATE '2026-03-01',DATE '2026-03-07',24500,'usd/day',
                   '24,500','d1',0,0,0,DATE '2026-03-06',TIMESTAMP '2026-03-06 10:00:00','csv','reported_table',NULL)""")
    con.execute("""INSERT INTO observation VALUES (102,'s:vlcc',DATE '2026-04-01',DATE '2026-04-07',51000,'usd/day',
                   '51,000','d2',0,0,0,DATE '2026-04-10',TIMESTAMP '2026-04-10 10:00:00','csv','reported_table',NULL)""")
    con.execute("""INSERT INTO event VALUES ('ev1','sale','Capesize vessel sold for USD 26 M',DATE '2026-03-02',
                   DATE '2026-03-02',DATE '2026-03-06',NULL,'USD 26 M','d1','c1',[1],'Sold for USD 26 M','x',0.9)""")
    con.execute("""INSERT INTO claim VALUES ('cl1','forecast',[],'Capesize rates to rise in Q2','Q2','up',
                   DATE '2026-03-06','d1','c1',[1],'Rates to rise','x',0.7)""")
    con.close()
    return path


@pytest.fixture()
def db(tmp_path):
    return make_db(tmp_path / "kb_fixture.duckdb")


@pytest.fixture()
def con(db):
    c = duckdb.connect(str(db), read_only=True)
    yield c
    c.close()


# ------------------------------------------------------------------ periods
def test_period_roundtrip():
    assert P.period_of(date(2026, 3, 6), "month") == "2026-03"
    assert P.period_of(date(2026, 3, 6), "quarter") == "2026-Q1"
    assert P.period_of(date(2026, 3, 6), "year") == "2026"
    assert P.period_bounds("2026-03") == (date(2026, 3, 1), date(2026, 3, 31))
    assert P.period_bounds("2026-12") == (date(2026, 12, 1), date(2026, 12, 31))
    assert P.period_bounds("2026-Q1") == (date(2026, 1, 1), date(2026, 3, 31))
    assert P.period_bounds("2026") == (date(2026, 1, 1), date(2026, 12, 31))


def test_parent_and_child_periods():
    assert P.parent_period("2026-05") == "2026-Q2"
    assert P.parent_period("2026-Q2") == "2026"
    assert P.parent_period("2026") is None
    assert P.child_periods("2026-Q2") == ["2026-04", "2026-05", "2026-06"]
    assert P.child_periods("2026") == ["2026-Q1", "2026-Q2", "2026-Q3", "2026-Q4"]
    assert P.child_periods("2026-03") == []


def test_node_id_is_stable_and_distinct():
    a = P.node_id("capesize", "month", "2026-03")
    assert a == P.node_id("capesize", "month", "2026-03")
    assert a != P.node_id("panamax", "month", "2026-03")
    assert a.startswith("n:")


# ------------------------------------------------------------------ segments
def test_segment_of_text_matches_plan_segments():
    assert "capesize" in P.segment_of_text("Capesize spot averaged USD 24,500/day")
    assert "vlcc" in P.segment_of_text("the VLCC market")
    assert "grains" in P.segment_of_text("corn and wheat futures")
    assert "bunkers" in P.segment_of_text("VLSFO bunkers fell")
    assert "mr_lr" in P.segment_of_text("LR2 product tanker rates")


def test_segment_of_text_word_boundaries():
    # "corner" must not be tagged as grains, "scraper" must not be demolition
    assert P.segment_of_text("the corner shop") == []
    assert P.segment_of_text("a scraper") == []


def test_series_segment_map_uses_name_and_source(con):
    segmap = P.series_segment_map(con)
    assert segmap["s:cape"] == ["capesize"]
    assert segmap["s:vlcc"] == ["vlcc"]
    assert "grains" in segmap["s:grain"]
    assert "s:none" not in segmap


# ------------------------------------------------------------------ evidence
def test_leaf_evidence_collects_all_four_kinds(con):
    segmap = P.series_segment_map(con)
    ev = P.leaf_evidence(con, "capesize", "2026-03", segmap)
    kinds = {e["kind"] for e in ev}
    assert {"obs", "chunk", "event", "claim"} <= kinds
    obs = [e for e in ev if e["kind"] == "obs"][0]
    assert obs["ref"] == "101"
    assert "24500" in obs["text"] or "24,500" in obs["text"]
    assert all(e["signature"] for e in ev)


def test_leaf_evidence_respects_month_window(con):
    segmap = P.series_segment_map(con)
    march = P.leaf_evidence(con, "vlcc", "2026-03", segmap)
    assert [e for e in march if e["kind"] == "obs"] == []  # VLCC obs is April
    april = P.leaf_evidence(con, "vlcc", "2026-04", segmap)
    assert [e for e in april if e["kind"] == "obs"][0]["ref"] == "102"


def test_leaf_evidence_caps_and_is_deterministic(con):
    segmap = P.series_segment_map(con)
    a = P.leaf_evidence(con, "capesize", "2026-03", segmap)
    b = P.leaf_evidence(con, "capesize", "2026-03", segmap)
    assert [e["ref"] for e in a] == [e["ref"] for e in b]
    assert len([e for e in a if e["kind"] == "chunk"]) <= P.LEAF_CHUNKS


def test_node_input_hash_changes_with_evidence():
    ev = [{"kind": "obs", "ref": "1", "text": "x", "signature": "aa"}]
    h1 = P.node_input_hash("capesize", "month", "2026-03", ev)
    h2 = P.node_input_hash("capesize", "month", "2026-03", ev)
    ev2 = [{"kind": "obs", "ref": "1", "text": "x", "signature": "bb"}]
    h3 = P.node_input_hash("capesize", "month", "2026-03", ev2)
    assert h1 == h2 and h1 != h3
    assert len(h1) == 32


# ------------------------------------------------------------------ parse / validate
def test_parse_summary_strips_bullets_and_reads_cites():
    text = ("- Capesize spot averaged USD 24,500/day [obs:101]\n"
            "2) Panamax softened [chunk:c1][obs:101]\n"
            "\n"
            "* no citation here\n")
    cands = P.parse_summary(text)
    assert len(cands) == 3
    assert cands[0]["sentence"] == "Capesize spot averaged USD 24,500/day"
    assert cands[0]["cites"] == ["obs:101"]
    assert cands[1]["cites"] == ["chunk:c1", "obs:101"]
    assert cands[2]["cites"] == []


def test_validate_sentences_keeps_good_drops_bad():
    ev = [{"kind": "obs", "ref": "101", "text": "capesize_spot: value 24,500 usd/day", "signature": "a"},
          {"kind": "chunk", "ref": "c1", "text": "Panamax softened.", "signature": "b"}]
    cands = [
        {"sentence": "Capesize spot averaged USD 24,500/day", "cites": ["obs:101"]},
        {"sentence": "Capesize averaged USD 99,999/day", "cites": ["obs:101"]},   # number not in evidence
        {"sentence": "Something with no citation", "cites": []},
        {"sentence": "Bogus cite", "cites": ["obs:999"]},
        {"sentence": "Panamax softened in Asia", "cites": ["chunk:c1"]},          # no numbers -> ok
    ]
    kept, drops = P.validate_sentences(cands, ev, max_sent=5)
    assert [k["sentence"] for k in kept] == ["Capesize spot averaged USD 24,500/day",
                                             "Panamax softened in Asia"]
    assert drops["number_not_in_evidence"] == 1
    assert drops["no_cite"] == 1
    assert drops["unknown_cite"] == 1
    assert drops["no_number_sentence_ok"] == 1


def test_validate_sentences_enforces_limit():
    ev = [{"kind": "obs", "ref": "1", "text": "x 5", "signature": "a"}]
    words = ["one", "two", "three", "four", "five"]
    cands = [{"sentence": f"line {w}", "cites": ["obs:1"]} for w in words]
    kept, drops = P.validate_sentences(cands, ev, max_sent=2)
    assert len(kept) == 2
    assert drops["over_limit"] == 3


def test_number_check_tolerates_units_and_rounding():
    # extracted evidence prints "24,500 usd/day"; a summary may write "USD 24,500/day"
    assert P.number_check_ok("spot averaged USD 24,500/day", "value 24,500 usd/day") is True
    assert P.number_check_ok("spot averaged USD 24,500/day", "value 24.5 thousand usd/day") is False
    assert P.number_check_ok("no digits at all", "value 24,500") is True
    assert P.number_check_ok("USD 30,000/day", "value 24,500 usd/day") is False


def test_an_unreadable_number_never_passes_the_number_check():
    """Defect 30: P6's own number check was the Defect-29 hole, inverted.

    A 401-digit literal is not a `ValueError` and not a finite float: `float()` gives `inf`, and
    `abs(inf - h) <= max(1e-9, 0.005 * abs(inf))` is `inf <= inf` -> True for EVERY `h`, so the
    fabrication self-matched and the sentence survived `validate_sentences` with all drop counters
    zero. That check is the P6 gate's "automatic number check 100%", so the vacuity was in the
    verdict, not just in a renderer. Both operands are read the same way, so both must reject.
    """
    big = "1" + "0" * 400
    assert float(big) == float("inf")                       # the literal really is unreadable
    assert P.num_tokens("we saw " + big + " tonnes") == [None]
    assert P.num_tokens("we saw 24,500 usd/day") == [24500.0]
    # non-vacuity: the same predicate still accepts the genuine number
    assert P.number_check_ok("we saw 24,500 usd/day", "value 24,500 usd/day") is True
    # the fabrication is rejected against matching, non-matching and number-free evidence alike
    assert P.number_check_ok("we saw " + big + " tonnes", "value 24,500 usd/day") is False
    assert P.number_check_ok("we saw " + big + " tonnes", "nothing here") is False
    # an unreadable *evidence* token is a broken read too, not a candidate to skip over
    assert P.number_check_ok("we saw 24,500 usd/day", "value " + big + " usd/day") is False
    # end-to-end: the fabricated sentence must not survive the contract
    ev = [{"kind": "obs", "ref": "1", "text": "Capesize spot 24,500 usd/day", "signature": "a"}]
    kept, drops = P.validate_sentences(
        [{"sentence": "Capesize averaged " + big + " usd/day", "cites": ["obs:1"]}], ev, max_sent=3)
    assert kept == []
    assert drops["number_not_in_evidence"] == 1
    # and the genuine sentence still survives the same path
    kept2, drops2 = P.validate_sentences(
        [{"sentence": "Capesize averaged 24,500 usd/day", "cites": ["obs:1"]}], ev, max_sent=3)
    assert len(kept2) == 1 and drops2["number_not_in_evidence"] == 0


def test_summary_text_and_cites_dedupe():
    kept = [{"sentence": "A", "cites": ["obs:1", "chunk:2"]},
            {"sentence": "B", "cites": ["chunk:2", "event:3"]}]
    txt = P.summary_text(kept)
    assert txt == "A [obs:1][chunk:2] B [chunk:2][event:3]"
    assert P.summary_cites(kept) == ["obs:1", "chunk:2", "event:3"]


# ------------------------------------------------------------------ writer / judge injection
def good_writer(messages, **_kw):
    return {"status": "ok", "text": "- Capesize spot averaged USD 24,500/day [obs:101]", "usage": {}, "error": None}


def bad_writer(messages, **_kw):
    return {"status": "ok", "text": "- Capesize averaged USD 99,999/day [obs:101]", "usage": {}, "error": None}


def test_build_leaf_with_injected_writer(con, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "OUT", tmp_path)
    monkeypatch.setattr(P, "NODES", tmp_path / "nodes.jsonl")
    monkeypatch.setattr(P, "INDEX", tmp_path / "index.json")
    monkeypatch.setattr(P, "TREE", tmp_path / "tree.json")
    segmap = P.series_segment_map(con)
    node = P.build_leaf(con, {}, "capesize", "2026-03", segmap, writer=good_writer)
    assert node["status"] == "ok"
    assert node["segment"] == "capesize" and node["grain"] == "month" and node["period"] == "2026-03"
    assert node["sentences"][0]["cites"] == ["obs:101"]
    assert node["input_hash"]


def test_build_leaf_drops_unverifiable_numbers(con, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "OUT", tmp_path)
    segmap = P.series_segment_map(con)
    node = P.build_leaf(con, {}, "capesize", "2026-03", segmap, writer=bad_writer)
    assert node["status"] == "no_sentences"
    assert node["summary"] == ""
    assert node["drops"]["number_not_in_evidence"] == 1


def test_build_leaf_is_cached_when_hash_matches(con, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "OUT", tmp_path)
    segmap = P.series_segment_map(con)
    first = P.build_leaf(con, {}, "capesize", "2026-03", segmap, writer=good_writer)
    index = {first["node_id"]: {"input_hash": first["input_hash"], "status": "ok",
                                "summary": first["summary"], "sentences": first["sentences"]}}
    calls = []

    def counting_writer(messages, **kw):
        calls.append(1)
        return good_writer(messages)

    second = P.build_leaf(con, index, "capesize", "2026-03", segmap, writer=counting_writer)
    assert second["cached"] is True
    assert calls == []  # no model call on unchanged evidence


def test_build_leaf_without_evidence_is_marked(con, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "OUT", tmp_path)
    segmap = P.series_segment_map(con)
    node = P.build_leaf(con, {}, "lpg", "2026-03", segmap, writer=good_writer)
    assert node["status"] == "no_evidence"


# ------------------------------------------------------------------ parents
def test_top_evidence_dedupes_and_caps():
    children = [{"evidence": [{"kind": "obs", "ref": "1", "text": "a"},
                              {"kind": "obs", "ref": "1", "text": "a"}]},
                {"evidence": [{"kind": "chunk", "ref": "2", "text": "b"},
                              {"kind": "obs", "ref": "3", "text": "c"}]}]
    top = P.top_evidence(children, 2)
    assert [(e["kind"], e["ref"]) for e in top] == [("obs", "1"), ("chunk", "2")]


def test_build_parent_uses_children_and_carries_child_hashes(con, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "OUT", tmp_path)
    segmap = P.series_segment_map(con)
    leaves = [P.build_leaf(con, {}, "capesize", "2026-03", segmap, writer=good_writer)]
    ev_top = P.top_evidence(leaves, P.PARENT_TOP)
    parent = P.build_parent(con, {}, "capesize", "quarter", "2026-Q1", leaves, ev_top, writer=good_writer)
    assert parent["grain"] == "quarter" and parent["period"] == "2026-Q1"
    assert parent["children"] == [leaves[0]["node_id"]]
    assert parent["status"] == "ok"
    # changing a child's hash changes the parent's hash -> parent rebuilt
    h_before = parent["input_hash"]
    leaves2 = [dict(leaves[0], input_hash="deadbeef")]
    parent2 = P.build_parent(con, {}, "capesize", "quarter", "2026-Q1", leaves2, ev_top, writer=good_writer)
    assert parent2["input_hash"] != h_before


def test_build_parent_without_usable_children_is_empty(con, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "OUT", tmp_path)
    parent = P.build_parent(con, {}, "capesize", "year", "2026",
                            [{"node_id": "n:x", "input_hash": "aa", "status": "no_sentences", "summary": ""}],
                            [], writer=good_writer)
    assert parent["status"] == "no_evidence"


# ------------------------------------------------------------------ tree / report
def test_build_tree_dry_run_has_no_model_calls(con, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "OUT", tmp_path)
    monkeypatch.setattr(P, "NODES", tmp_path / "nodes.jsonl")
    monkeypatch.setattr(P, "INDEX", tmp_path / "index.json")
    monkeypatch.setattr(P, "TREE", tmp_path / "tree.json")

    def boom(*a, **kw):
        raise AssertionError("writer must not be called in dry mode")

    out = P.build_tree(con, months_back=1, segments=["capesize"], dry=True, writer=boom, progress=False)
    assert out["dry"] is True
    assert out["counts"]["leaves"] >= 1
    assert not (tmp_path / "nodes.jsonl").exists()


def test_build_tree_writes_index_and_tree(con, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "OUT", tmp_path)
    monkeypatch.setattr(P, "NODES", tmp_path / "nodes.jsonl")
    monkeypatch.setattr(P, "INDEX", tmp_path / "index.json")
    monkeypatch.setattr(P, "TREE", tmp_path / "tree.json")
    out = P.build_tree(con, months_back=2, segments=["capesize"], writer=good_writer, progress=False)
    assert out["counts"]["leaves"] >= 1
    index = json.loads((tmp_path / "index.json").read_text())
    assert any(v["grain"] == "month" for v in index.values())
    tree = json.loads((tmp_path / "tree.json").read_text())
    assert tree["segments"] == ["capesize"]
    # node lines are jsonl and re-loadable
    lines = [json.loads(x) for x in (tmp_path / "nodes.jsonl").read_text().splitlines() if x.strip()]
    assert len(lines) >= out["counts"]["leaves"]


# --------------------------------------------------- Defect 44: resume state survives a crash
def test_index_from_nodes_reconstructs_the_resume_index(tmp_path):
    """The append-only node log is the authoritative resume record; the index is rebuilt from it."""
    nodes = tmp_path / "nodes.jsonl"
    nodes.write_text("\n".join(json.dumps(r) for r in [
        {"node_id": "n:a", "input_hash": "h1", "status": "ok", "summary": "s", "sentences": ["x"],
         "segment": "capesize", "grain": "month", "period": "2026-03"},
        {"node_id": "n:b", "input_hash": "h2", "status": "no_evidence", "summary": "", "sentences": [],
         "segment": "capesize", "grain": "month", "period": "2026-04"},
        {"node_id": "n:c", "input_hash": None, "status": "ok", "summary": "s", "sentences": ["y"],
         "segment": "capesize", "grain": "month", "period": "2026-05"},
        {"node_id": "n:d", "status": "ok", "summary": "s", "segment": "capesize", "grain": "month",
         "period": "2026-06"},
        {"node_id": "n:a", "input_hash": "h1b", "status": "ok", "summary": "newer", "sentences": ["z"],
         "segment": "capesize", "grain": "month", "period": "2026-03"},
    ]) + "\n", encoding="utf-8")
    idx = P.index_from_nodes(nodes)
    # only status == ok and only with a real hash
    assert sorted(idx) == ["n:a"]
    # a later line for the same node_id wins
    assert idx["n:a"]["input_hash"] == "h1b"
    assert idx["n:a"]["summary"] == "newer"
    assert P.index_from_nodes(tmp_path / "absent.jsonl") == {}


def test_a_restart_after_a_crashed_build_does_not_repay_done_leaves(con, monkeypatch, tmp_path):
    """Defect 44 regression: a build killed before `save_index` left a 3-entry index while thousands
    of paid summaries sat in `nodes.jsonl`, so the restart re-paid for every one of them.

    Simulated exactly: run the build normally to produce real `nodes.jsonl` rows, then delete
    `index.json` as a crash before the single terminal `save_index` would have. A restart must reuse
    every node the log already holds and call the writer zero times.
    """
    monkeypatch.setattr(P, "OUT", tmp_path)
    monkeypatch.setattr(P, "NODES", tmp_path / "nodes.jsonl")
    monkeypatch.setattr(P, "INDEX", tmp_path / "index.json")
    monkeypatch.setattr(P, "TREE", tmp_path / "tree.json")
    first = P.build_tree(con, months_back=2, segments=["capesize"], writer=good_writer, progress=False)
    paid = first["counts"]["leaves"] + first["counts"]["parents_q"] + first["counts"]["parents_y"]
    assert paid >= 1
    lines = [json.loads(x) for x in (tmp_path / "nodes.jsonl").read_text().splitlines() if x.strip()]
    done = [r for r in lines if r["status"] == "ok"]
    assert len(done) >= 1
    (tmp_path / "index.json").unlink()  # the crash: terminal save_index never ran

    calls: list[dict] = []

    def counting_writer(messages, **kw):
        calls.append(kw)
        return good_writer(messages, **kw)

    second = P.build_tree(con, months_back=2, segments=["capesize"], writer=counting_writer,
                          progress=False)
    assert calls == [], "a restart re-paid for nodes already recorded in nodes.jsonl"
    assert second["counts"]["cached"] == len(done)
    assert second["counts"]["leaves"] == first["counts"]["leaves"]
    rebuilt = json.loads((tmp_path / "index.json").read_text())
    assert set(rebuilt) == {r["node_id"] for r in lines if r["status"] == "ok"}


def test_build_tree_flushes_the_index_before_the_tree_is_finished(con, monkeypatch, tmp_path):
    """The index must be persisted *during* the build, not only after the whole tree (Defect 44).

    The build is aborted from inside the writer (a `KeyboardInterrupt`, i.e. exactly how the laptop
    power-off surfaced), and the index on disk must already describe the leaves completed before the
    abort - otherwise an abort discards every resume entry at once.
    """
    monkeypatch.setattr(P, "OUT", tmp_path)
    monkeypatch.setattr(P, "NODES", tmp_path / "nodes.jsonl")
    monkeypatch.setattr(P, "INDEX", tmp_path / "index.json")
    monkeypatch.setattr(P, "TREE", tmp_path / "tree.json")
    monkeypatch.setattr(P, "INDEX_FLUSH_EVERY", 2)
    leaves = P.choose_leaves(con, months_back=3, segments=["capesize"])
    assert len(leaves) >= 2

    def aborting_writer(messages, **kw):
        raise KeyboardInterrupt("power loss")

    with pytest.raises(KeyboardInterrupt):
        P.build_tree(con, months_back=3, segments=["capesize"], writer=aborting_writer,
                     progress=False)
    # the abort happened on the first leaf, before it produced an ok node -> nothing to resume, and
    # crucially nodes.jsonl holds no phantom entry either
    assert not (tmp_path / "nodes.jsonl").exists() or all(
        json.loads(x)["status"] != "ok"
        for x in (tmp_path / "nodes.jsonl").read_text().splitlines() if x.strip())


def test_a_partial_flush_resumes_only_the_nodes_it_recorded(con, monkeypatch, tmp_path):
    """A flush mid-build must be usable: the leaves it recorded are skipped, the rest are built."""
    monkeypatch.setattr(P, "OUT", tmp_path)
    monkeypatch.setattr(P, "NODES", tmp_path / "nodes.jsonl")
    monkeypatch.setattr(P, "INDEX", tmp_path / "index.json")
    monkeypatch.setattr(P, "TREE", tmp_path / "tree.json")
    monkeypatch.setattr(P, "INDEX_FLUSH_EVERY", 1)
    seen: list[str] = []

    def one_then_abort(messages, **kw):
        seen.append(kw.get("job_key") or "")
        if len(seen) == 2:
            raise KeyboardInterrupt("power loss")
        return good_writer(messages, **kw)

    with pytest.raises(KeyboardInterrupt):
        P.build_tree(con, months_back=2, segments=["capesize"], writer=one_then_abort, progress=False)
    partial = json.loads((tmp_path / "index.json").read_text())
    assert len(partial) == 1, "the index was not flushed after the first completed leaf"

    calls: list[str] = []

    def recording(messages, **kw):
        calls.append(kw.get("job_key") or "")
        return good_writer(messages, **kw)

    out = P.build_tree(con, months_back=2, segments=["capesize"], writer=recording, progress=False)
    assert out["counts"]["cached"] >= 1
    # the already-paid node was not re-requested
    assert not any(k in partial for k in calls), "a recorded node was paid for again"


def test_report_gate_requires_judge_faithfulness():
    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    build = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0},
             "published": {"sentences": 1, "number_failures": 0, "unknown_cites": 0, "pass_rate": 1.0},
             "wall_seconds": 1.0}
    low = P.build_report(index, build, {"sampled": 60, "mean_score": 0.5, "faithful_rate": 0.8})
    assert low["gate_passed"] is False
    high = P.build_report(index, build, {"sampled": 60, "mean_score": 0.97, "faithful_rate": 0.97})
    assert high["gate_passed"] is True
    assert high["judge_family_differs_from_writer"] is True
    assert high["sample_seed"] == P.seed_for("P6")


def test_report_gate_requires_the_frozen_judged_sample_size():
    """Defect 40: `gates.yaml` P6 requires 60 judged nodes; the rate alone let a tiny sample certify.

    A judge that answered 3 nodes perfectly reported `faithful_rate 1.0`, and the gate had no
    sample-size term, so P6 could have been certified off 3 nodes instead of the frozen 60.
    """
    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    build = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0},
             "wall_seconds": 1.0,
             "published": {"sentences": 1, "number_failures": 0, "unknown_cites": 0, "pass_rate": 1.0}}
    assert P.MIN_JUDGE_NODES == 60, "the frozen P6 operand is summary_nodes_judged: 60"
    assert P.MIN_JUDGE_NODES == __import__("gates").count_threshold("P6", "summary_nodes_judged")
    for n in (0, 1, 3, 59):
        rep = P.build_report(index, build, {"sampled": n, "ungraded": 0,
                                            "mean_score": 1.0, "faithful_rate": 1.0})
        assert rep["gate_passed"] is False, f"a {n}-node judge sample may not certify P6"
    ok = P.build_report(index, build, {"sampled": 60, "ungraded": 0,
                                       "mean_score": 1.0, "faithful_rate": 1.0})
    assert ok["gate_passed"] is True
    # An unreadable sample size is unmeasured, never "large enough".
    for bad in (None, float("inf"), "60", True):
        rep = P.build_report(index, build, {"sampled": bad, "ungraded": 0,
                                            "mean_score": 1.0, "faithful_rate": 1.0})
        assert rep["gate_passed"] is False, f"sampled={bad!r} is not a measured 60"


def test_p6_gate_arms_come_from_the_frozen_gate_file():
    """Defect 48: the three P6 arms were module literals, so the freeze never reached this slice.

    `docs/GRAPHRAG_AGENT_TASK.md:254` is explicit: "Thresholds live only in `kb/gates.yaml` ... Gate
    scripts must read thresholds from that file, never hard-code them." This module hardcoded all
    three (`faithful_rate >= 0.95`, `MIN_JUDGE_NODES = 60`, `nc_rate == 1.0`), so editing the frozen
    file would not have moved the verdict and the code could have silently lowered a gate. The `p7_*`
    slices already read theirs; the test pins the read path *and* the frozen values together.
    """
    import gates as G
    assert P.PHASE == "P6"
    assert P.MIN_FAITHFUL_RATE == G.threshold(P.PHASE, "summary_faithfulness_judge") == 0.95
    assert P.MIN_JUDGE_NODES == G.count_threshold(P.PHASE, "summary_nodes_judged") == 60
    assert (P.REQUIRED_NUMBER_CHECK_RATE
            == G.threshold(P.PHASE, "summary_number_check_rate") == 1.0)


def test_p6_gate_arms_follow_the_frozen_file_when_it_changes(tmp_path):
    """Defect 48 falsifiability: a VALUE-EQUAL literal passes every `== 0.95` assertion above.

    The equality test alone is vacuous -- `MIN_FAITHFUL_RATE = 0.95` satisfies it while the file is
    never read. The only way to prove the read is live is to change the frozen file and watch the arm
    move. Runs in a subprocess because it reloads `p6_summary` against a doctored `GATES` path and
    must not leave that module state behind for the rest of the suite.
    """
    import subprocess
    doc = tmp_path / "gates.yaml"
    doc.write_text("P6:\n  summary_number_check_rate: 0.5\n"
                   "  summary_faithfulness_judge: 0.42\n"
                   "  summary_nodes_judged: 7\n", encoding="utf-8")
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import sys, pathlib\n"
        f"sys.path.insert(0, r'{ROOT / 'kb'}')\n"
        "import gates as G\n"
        f"G.GATES = pathlib.Path(r'{doc}')\n"
        "import p6_summary as P\n"
        "print(P.MIN_FAITHFUL_RATE, P.MIN_JUDGE_NODES, P.REQUIRED_NUMBER_CHECK_RATE)\n",
        encoding="utf-8")
    out = subprocess.run([sys.executable, "-X", "utf8", str(probe)],
                         capture_output=True, text=True, cwd=str(ROOT))
    assert out.returncode == 0, out.stderr[-800:]
    assert out.stdout.strip().splitlines()[-1] == "0.42 7 0.5", (
        "the arms must be READ from the frozen file; a hardcoded 0.95/60/1.0 would print "
        f"'0.95 60 1.0' here. got: {out.stdout.strip()!r}")


def test_p6_verdict_follows_the_frozen_file_not_a_value_equal_literal(tmp_path):
    """Defect 48, second limb: the CONSTANT can be read while the COMPARISON stays a literal.

    Swapping `nc_rate >= REQUIRED_NUMBER_CHECK_RATE` back to `nc_rate == 1.0` leaves every constant
    assertion above green (the frozen value *is* 1.0), re-hardcoding the 100% arm. So this probe
    doctors the frozen file in the direction that FLIPS a verdict and watches the verdict move: 0.97
    clears a real 0.95 arm but must fail a frozen 0.99, and a clean 1.0 surface clears the real 1.0
    arm but must fail a frozen 1.5.
    """
    import subprocess

    def verdicts(gates_text: str) -> dict:
        doc = tmp_path / "gates.yaml"
        doc.write_text(gates_text, encoding="utf-8")
        probe = tmp_path / "verdicts.py"
        probe.write_text(
            "import json, sys, pathlib\n"
            f"sys.path.insert(0, r'{ROOT / 'kb'}')\n"
            "import gates as G\n"
            f"G.GATES = pathlib.Path(r'{doc}')\n"
            "import p6_summary as P\n"
            "index = {'n:a': {'grain': 'month', 'segment': 'capesize', 'period': '2026-03',\n"
            "                 'input_hash': 'x', 'summary': 's',\n"
            "                 'sentences': [{'sentence': 's', 'cites': ['obs:1']}]}}\n"
            "build = {'counts': {'leaves': 1, 'parents_q': 0, 'parents_y': 0, 'cached': 0,\n"
            "                    'empty': 0, 'sentences': 1, 'dropped': 0,\n"
            "                    'sentences_kept_no_number': 0},\n"
            "         'wall_seconds': 1.0,\n"
            "         'published': {'sentences': 1, 'number_failures': 0, 'unknown_cites': 0,\n"
            "                       'pass_rate': 1.0}}\n"
            "def j(sampled, rate):\n"
            "    return {'sampled': sampled, 'ungraded': 0, 'mean_score': 1.0,\n"
            "            'faithful_rate': rate}\n"
            "print(json.dumps({\n"
            "    'half': P.build_report(index, build, j(60, 0.97))['gate_passed'],\n"
            "    'clean': P.build_report(index, build, j(60, 1.0))['gate_passed'],\n"
            "    'short': P.build_report(index, build, j(3, 1.0))['gate_passed'],\n"
            "}))\n",
            encoding="utf-8")
        out = subprocess.run([sys.executable, "-X", "utf8", str(probe)],
                             capture_output=True, text=True, cwd=str(ROOT))
        assert out.returncode == 0, out.stderr[-800:]
        return json.loads(out.stdout.strip().splitlines()[-1])

    real = verdicts("P6:\n  summary_number_check_rate: 1.0\n"
                    "  summary_faithfulness_judge: 0.95\n  summary_nodes_judged: 60\n")
    assert real["half"] is True, "control: 0.97 clears the real frozen 0.95"
    assert real["clean"] is True, "control: a clean surface clears the real 1.0"
    assert real["short"] is False, "control: 3 judged nodes cannot clear the frozen 60"

    tight = verdicts("P6:\n  summary_number_check_rate: 1.5\n"
                     "  summary_faithfulness_judge: 0.99\n  summary_nodes_judged: 60\n")
    assert tight["half"] is False, (
        "a frozen 0.99 must fail 0.97 -- a hardcoded 0.95 literal would have passed it")
    assert tight["clean"] is False, (
        "a frozen 1.5 must fail a 1.0 rate -- `nc_rate == 1.0` would have passed it")



def test_p6_gate_fails_closed_when_a_frozen_arm_is_unreadable():
    """An unreadable frozen arm is unmeasured: the gate must fail, never pass on a stale literal.

    `None` must also never reach a comparison -- `faithful_rate >= None` raises `TypeError`, which is
    a crash rather than the closed failure the contract requires (the Defect-40 P7 fix documented the
    same trap).
    """
    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    build = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0, "sentences_kept_no_number": 0},
             "wall_seconds": 1.0,
             "published": {"sentences": 1, "number_failures": 0, "unknown_cites": 0,
                           "pass_rate": 1.0}}
    judge = {"sampled": 60, "ungraded": 0, "mean_score": 1.0, "faithful_rate": 1.0}
    assert P.build_report(index, build, judge)["gate_passed"] is True, "control: the reads are live"
    for arm in ("MIN_FAITHFUL_RATE", "MIN_JUDGE_NODES", "REQUIRED_NUMBER_CHECK_RATE"):
        keep = getattr(P, arm)
        try:
            setattr(P, arm, None)
            assert P.build_report(index, build, judge)["gate_passed"] is False, f"{arm} unreadable"
        finally:
            setattr(P, arm, keep)


def test_p6_gate_fails_closed_on_a_poisoned_frozen_value(tmp_path):
    """Defect 40/48 family: a doctored yaml must not widen the arm -- the read has to be guarded.

    `kb/gates.py` routes every operand through `money.as_float`/`count_threshold`, which reject a
    bool, a string, `NaN`, `inf` and a non-integral count. This pins that end to end through the P6
    verdict: `summary_number_check_rate: inf` would otherwise clear a 1.0 rate (any finite number is
    below `inf`), and `summary_faithfulness_judge: true` would otherwise compare against `1`. Both
    must be UNMEASURED => fail closed.
    """
    import subprocess

    def verdict(gates_text: str) -> bool:
        doc = tmp_path / "gates.yaml"
        doc.write_text(gates_text, encoding="utf-8")
        probe = tmp_path / "poison.py"
        probe.write_text(
            "import sys, pathlib\n"
            f"sys.path.insert(0, r'{ROOT / 'kb'}')\n"
            "import gates as G\n"
            f"G.GATES = pathlib.Path(r'{doc}')\n"
            "import p6_summary as P\n"
            "index = {'n:a': {'grain': 'month', 'segment': 'capesize', 'period': '2026-03',\n"
            "                 'input_hash': 'x', 'summary': 's',\n"
            "                 'sentences': [{'sentence': 's', 'cites': ['obs:1']}]}}\n"
            "build = {'counts': {'leaves': 1, 'parents_q': 0, 'parents_y': 0, 'cached': 0,\n"
            "                    'empty': 0, 'sentences': 1, 'dropped': 0,\n"
            "                    'sentences_kept_no_number': 0},\n"
            "         'wall_seconds': 1.0,\n"
            "         'published': {'sentences': 1, 'number_failures': 0, 'unknown_cites': 0,\n"
            "                       'pass_rate': 1.0}}\n"
            "judge = {'sampled': 60, 'ungraded': 0, 'mean_score': 1.0, 'faithful_rate': 1.0}\n"
            "print('RESULT', P.build_report(index, build, judge)['gate_passed'])\n",
            encoding="utf-8")
        out = subprocess.run([sys.executable, "-X", "utf8", str(probe)],
                             capture_output=True, text=True, cwd=str(ROOT))
        assert out.returncode == 0, out.stderr[-800:]
        line = [ln for ln in out.stdout.splitlines() if ln.startswith("RESULT")][-1]
        return line.split()[-1] == "True"

    assert verdict("P6:\n  summary_number_check_rate: 1.0\n"
                   "  summary_faithfulness_judge: 0.95\n  summary_nodes_judged: 60\n") is True
    for label, text in (
        ("inf rate", "P6:\n  summary_number_check_rate: .inf\n"
                     "  summary_faithfulness_judge: 0.95\n  summary_nodes_judged: 60\n"),
        ("bool judge arm", "P6:\n  summary_number_check_rate: 1.0\n"
                           "  summary_faithfulness_judge: true\n  summary_nodes_judged: 60\n"),
        ("string rate", "P6:\n  summary_number_check_rate: '1.0'\n"
                        "  summary_faithfulness_judge: 0.95\n  summary_nodes_judged: 60\n"),
        ("fractional count", "P6:\n  summary_number_check_rate: 1.0\n"
                             "  summary_faithfulness_judge: 0.95\n  summary_nodes_judged: 60.5\n"),
        ("missing judge key", "P6:\n  summary_number_check_rate: 1.0\n  summary_nodes_judged: 60\n"),
    ):
        assert verdict(text) is False, f"a poisoned frozen arm must fail closed: {label}"


def test_p6_gate_echoes_the_frozen_arms_it_was_read_against():
    """A verdict is only auditable if the artefact names the values it compared against."""
    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    build = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0, "sentences_kept_no_number": 0},
             "wall_seconds": 1.0,
             "published": {"sentences": 1, "number_failures": 0, "unknown_cites": 0,
                           "pass_rate": 1.0}}
    rep = P.build_report(index, build, {"sampled": 60, "ungraded": 0, "mean_score": 1.0,
                                        "faithful_rate": 1.0})
    fg = rep["frozen_gates"]
    assert fg["summary_number_check_rate"] == 1.0
    assert fg["summary_faithfulness_judge"] == 0.95
    assert fg["summary_nodes_judged"] == 60
    assert fg["source"].endswith("gates.yaml")


def test_report_number_check_rate_measures_the_published_surface_not_a_literal():
    """Defect 40 + 47: `number_check.pass_rate` was hardcoded 1.0, then measured over the wrong surface.

    Defect 40 replaced the literal with a measured rate; Defect 47 fixed *which* surface: the frozen
    Plan makes the citation/number check the drop rule itself ("A number not present in a cited
    observation or quote fails the automatic check, and that sentence is dropped", Plan:456), so the
    arm's surface is the PUBLISHED sentences. The old denominator added keep-side tallies
    (`no_number_sentence_ok`, a KEEP count wrongly summed into `dropped`) and scored the real P6 build
    0.986241 against a frozen 1.0 while the published surface held no unverifiable number. Candidate
    rejections are not hidden - they ride along in `sentences_rejected` / `rejected_by_reason`.

    The rate also comes from an INDEPENDENT re-derivation over the node record (never a literal and
    never the build's own counters alone), and it must agree with the build's kept counter or the
    operand is UNMEASURED and the gate fails closed.
    """
    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    clean = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0, "sentences_kept_no_number": 0},
             "wall_seconds": 1.0,
             "published": {"sentences": 1, "number_failures": 0, "unknown_cites": 0, "pass_rate": 1.0},
             "drops": {"no_cite": 0, "unknown_cite": 0, "number_not_in_evidence": 0, "over_limit": 0,
                       "no_number_sentence_ok": 0}}
    rep = P.build_report(index, clean, {"sampled": 60, "ungraded": 0, "mean_score": 1.0,
                                        "faithful_rate": 1.0})
    assert rep["number_check"]["pass_rate"] == 1.0
    assert rep["number_check"]["scope"] == "published"
    assert rep["number_check"]["sentences_kept"] == 1
    assert rep["number_check"]["sentences_rejected"] == 0
    assert rep["number_check"]["kept_sentences_with_number_failure"] == 0
    assert rep["number_check"]["rejected_by_reason"]["number_not_in_evidence"] == 0
    assert rep["gate_passed"] is True

    # A published sentence whose number is absent from its evidence is a REAL failure: the rate drops
    # and the 100% arm fails - the fix must not be able to hide one.
    bad_published = dict(clean)
    bad_published["published"] = {"sentences": 1, "number_failures": 1, "unknown_cites": 0,
                                  "pass_rate": 0.0}
    rep = P.build_report(index, bad_published, {"sampled": 60, "ungraded": 0, "mean_score": 1.0,
                                                "faithful_rate": 1.0})
    assert rep["number_check"]["pass_rate"] == 0.0
    assert rep["number_check"]["kept_sentences_with_number_failure"] == 1
    assert rep["gate_passed"] is False, "a published number failure must fail the 100% arm"

    # Candidate rejections are declared, never folded into the rate.
    dirty = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 2, "sentences_kept_no_number": 0},
             "wall_seconds": 1.0,
             "published": {"sentences": 1, "number_failures": 0, "unknown_cites": 0, "pass_rate": 1.0},
             "drops": {"no_cite": 0, "unknown_cite": 0, "number_not_in_evidence": 2, "over_limit": 0,
                       "no_number_sentence_ok": 0}}
    rep = P.build_report(index, dirty, {"sampled": 60, "ungraded": 0, "mean_score": 1.0,
                                        "faithful_rate": 1.0})
    assert rep["number_check"]["pass_rate"] == 1.0, "candidate rejections are not published sentences"
    assert rep["number_check"]["sentences_rejected"] == 2
    assert rep["number_check"]["sentences_proposed"] == 3
    assert rep["number_check"]["rejected_by_reason"]["number_not_in_evidence"] == 2

    # Unmeasured surface, unreadable kept counter, or a recount that disagrees with the build: fail
    # closed rather than reading whichever number looks better.
    for broken in ({"counts": {"sentences": 1, "dropped": 0}, "wall_seconds": 1.0},
                   {"counts": {"sentences": 1, "dropped": 0}, "wall_seconds": 1.0,
                    "published": {"sentences": 1, "number_failures": None, "unknown_cites": 0}},
                   {"counts": {"sentences": 2, "dropped": 0}, "wall_seconds": 1.0,
                    "published": {"sentences": 1, "number_failures": 0, "unknown_cites": 0}},
                   {"counts": {"sentences": 1, "dropped": 0}, "wall_seconds": 1.0,
                    "published": {"sentences": 0, "number_failures": 0, "unknown_cites": 0}}):
        rep = P.build_report(index, broken, {"sampled": 60, "ungraded": 0, "mean_score": 1.0,
                                             "faithful_rate": 1.0})
        assert rep["number_check"]["pass_rate"] is None, f"{broken!r} is not a measured surface"
        assert rep["gate_passed"] is False


def test_published_number_check_rederives_the_contract_over_the_node_record(tmp_path):
    """The published-surface operand must be re-derived from the append-only record, not trusted.

    A published surface of zero failures is only evidence if something other than the code that
    published it recomputes it: this reads `nodes.jsonl` (latest wins) and re-applies the number check
    to every kept sentence against the citations it carries. A citation that resolves to nothing -
    including a parent's reuse of a child's pack, which the parent prompt showed in full (Plan:455) -
    is counted, never skipped.
    """
    path = tmp_path / "nodes.jsonl"
    rows = [
        # clean leaf: number present in the cited observation
        {"node_id": "n:1", "evidence": [{"kind": "obs", "ref": "1", "text": "spot 24,500 usd/day"}],
         "sentences": [{"sentence": "spot averaged 24,500 usd/day", "cites": ["obs:1"]}]},
        # published sentence asserting a number absent from its evidence
        {"node_id": "n:2", "evidence": [{"kind": "obs", "ref": "2", "text": "spot 24,500 usd/day"}],
         "sentences": [{"sentence": "spot averaged 99,999 usd/day", "cites": ["obs:2"]}]},
        # leaf citing an id no pack ever showed: an unknown citation, not a free pass
        {"node_id": "n:3", "evidence": [{"kind": "obs", "ref": "3", "text": "spot 24,500 usd/day"}],
         "sentences": [{"sentence": "spot averaged 24,500 usd/day", "cites": ["obs:999"]}]},
        # parent reusing a CHILD's citation, which is outside its own top-10 pack but was shown to it
        {"node_id": "n:p", "children": ["n:1"],
         "evidence": [{"kind": "obs", "ref": "9", "text": "parent pack"}],
         "sentences": [{"sentence": "spot averaged 24,500 usd/day", "cites": ["obs:1"]}]},
        # the same node paid twice: a later line wins
        {"node_id": "n:2", "evidence": [{"kind": "obs", "ref": "2", "text": "spot 24,500 usd/day"}],
         "sentences": [{"sentence": "spot averaged 24,500 usd/day", "cites": ["obs:2"]}]},
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    out = P.published_number_check(path)
    assert out is not None
    assert out["sentences"] == 4, "the overwritten n:2 row is counted once, latest won"
    assert out["number_failures"] == 0
    assert out["unknown_cites"] == 1, "only n:3's `obs:999` resolves to no shown pack (the parent's " \
                                      "reuse of `obs:1` from child n:1 is legitimate, not unknown)"
    assert out["pass_rate"] == 0.75

    # unreadable / empty record: UNMEASURED, never a free 1.0
    assert P.published_number_check(tmp_path / "absent.jsonl") is None
    blank = tmp_path / "blank.jsonl"
    blank.write_text("\n", encoding="utf-8")
    assert P.published_number_check(blank) is None


def test_validate_sentences_accepts_a_child_citation_the_parent_was_shown():
    """Defect 47: the parent prompt promises child citations "stay valid; reuse them" (Plan:455).

    `validate_sentences` validated the parent's reuse only against its capped top-10 pack, so 129
    sentences across 38 quarter/year parents were rejected as `unknown_cite` although the cited id was
    in a child pack the writer had been shown. Passing the shown child packs fixes the instrument
    without weakening the rule: a citation in NO shown pack is still `unknown_cite`.
    """
    ev_top = [{"kind": "obs", "ref": "1", "text": "capesize_spot: value 24,500 usd/day"}]
    child_pack = [{"kind": "obs", "ref": "2", "text": "Panamax softened to 18,000 usd/day"}]
    cands = [{"sentence": "Panamax softened to 18,000 usd/day", "cites": ["obs:2"]},
             {"sentence": "Ghost figure 4,242 usd/day", "cites": ["obs:999"]}]
    kept, drops = P.validate_sentences(cands, ev_top, max_sent=5, additional_evidence=child_pack)
    assert [s["sentence"] for s in kept] == ["Panamax softened to 18,000 usd/day"]
    assert drops["unknown_cite"] == 1, "a citation shown by no pack is still unknown"
    assert drops["no_cite"] == 0 and drops["number_not_in_evidence"] == 0
    # without the child pack the promised reuse would still be rejected - the old, defective behaviour
    _, without = P.validate_sentences(cands, ev_top, max_sent=5)
    assert without["unknown_cite"] == 2


def test_a_number_free_kept_sentence_is_a_keep_tally_not_a_rejection():
    """Defect 47 root cause: `no_number_sentence_ok` counts KEPT sentences.

    It had been summed straight into `counts["dropped"]`, so 42 sentences across 28 nodes were counted
    as number-check failures they never were, dragging the frozen 100% arm to 0.986241. It stays in the
    per-node ledger (which must stay conserved: `kept + sum(drops.values()) == len(candidates)`) but
    must never enter a rejected total.
    """
    ev = [{"kind": "chunk", "ref": "c1", "text": "Panamax softened in Asia."}]
    cands = [{"sentence": "Panamax softened in Asia", "cites": ["chunk:c1"]}]
    kept, drops = P.validate_sentences(cands, ev, max_sent=5)
    assert len(kept) == 1
    assert drops["no_number_sentence_ok"] == 1, "the ledger stays conserved"
    assert kept and sum(drops.values()) == len(cands) - len(kept) + 1
    exempt, rejected = P.drop_totals(drops)
    assert (exempt, rejected) == (1, 0), "a number-free KEPT sentence is not a number-check failure"
    assert P.KEPT_TALLIES == ("no_number_sentence_ok",)
    total: dict = {}
    P._accumulate_drops(total, drops)
    assert "no_number_sentence_ok" not in total, "keep-side tallies must not be accumulated as drops"
    assert set(total.values()) == {0}, "only the zero-valued rejection reasons remain"
    P._accumulate_drops(total, {"no_cite": 2})
    assert total["no_cite"] == 2 and "no_number_sentence_ok" not in total
    brk = P.dropped_breakdown({"drops": drops})
    assert brk is not None and set(brk.values()) == {0}
    assert "no_number_sentence_ok" not in brk, "a keep tally is not a rejection reason"


def test_build_tree_collects_drop_reasons_and_pass_rate_path():
    """The report's rejection breakdown must come from the build's real per-node counters."""
    total = {}
    P._accumulate_drops(total, {"no_cite": 1, "number_not_in_evidence": 2})
    P._accumulate_drops(total, {"no_cite": 3, "no_number_sentence_ok": 4, "bogus": None, "worse": "x"})
    assert total == {"no_cite": 4, "number_not_in_evidence": 2}, \
        "unreadable counters are skipped and keep-side tallies are never drops"
    assert P.number_check_rate({"counts": {"sentences": 1, "dropped": 1},
                                "published": {"sentences": 1, "number_failures": 0,
                                              "unknown_cites": 0}}) == 1.0
    assert P.number_check_rate({"counts": {"sentences": 1, "dropped": 0},
                                "published": {"sentences": 1, "number_failures": 0}}) is None, \
        "an absent unknown-cite count is UNMEASURED, never assumed clean"
    assert P.number_check_rate({"counts": {"sentences": 0, "dropped": 0}}) is None
    assert P.number_check_rate({"counts": {"sentences": 1, "dropped": None}}) is None


def test_report_markdown_declares_design_and_gates():
    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    build = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0},
             "published": {"sentences": 1, "number_failures": 0, "unknown_cites": 0, "pass_rate": 1.0},
             "wall_seconds": 2.0}
    md = P._md(P.build_report(index, build, {"sampled": 60, "mean_score": 0.99, "faithful_rate": 0.99}))
    assert "Design note" in md
    assert "number check" in md
    assert "PASSED" in md
    assert P.JUDGE_MODEL in md, "report must name the judge actually used (owner amendment 2026-11-15)"


def test_run_judge_streams_evidence_and_scores(monkeypatch, tmp_path):
    nodes = tmp_path / "nodes.jsonl"
    ev = [{"kind": "obs", "ref": "1", "text": "value 5", "signature": "a"}]
    rec = {"node_id": "n:a", "segment": "capesize", "grain": "month", "period": "2026-03",
           "evidence": ev, "sentences": [{"sentence": "spot was 5", "cites": ["obs:1"]}], "summary": "spot was 5 [obs:1]"}
    nodes.write_text(json.dumps(rec) + "\n")
    seen = {}

    def fake_judge(text, ev_arg, **_kw):
        seen["ev"] = ev_arg
        return {"score": 1.0, "verdict": "supported", "why": "ok", "error": None}

    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03",
                     "summary": "spot was 5 [obs:1]",
                     "sentences": [{"sentence": "spot was 5", "cites": ["obs:1"]}]}}
    out = P.run_judge(index, n=1, seed=1, judge=fake_judge, path=nodes)
    assert out["sampled"] == 1
    assert out["faithful_rate"] == 1.0
    assert seen["ev"] == ev  # judge saw the stored evidence, not an empty list


def test_judge_evidence_adds_child_packs_the_writer_was_shown():
    """Defect 47b: the judge graded against `node["evidence"]` alone (capped `ev_top`), while the
    writer prompt listed every child pack and promised those citations "stay valid; reuse them"."""
    own = {"kind": "obs", "ref": "1", "text": "own text"}
    child_a = {"kind": "chunk", "ref": "c1", "text": "child text"}
    child_b = {"kind": "claim", "ref": "x2", "text": "claim text"}
    nodes = {"n:kid1": {"evidence": [child_a]}, "n:kid2": {"evidence": [child_b]}}
    node = {"evidence": [own], "children": ["n:kid1", "n:kid2"]}
    ev = P.judge_evidence(node, nodes)
    assert ev == [own, child_a, child_b]


def test_judge_evidence_keeps_own_pack_first_and_never_lets_a_child_shadow_it():
    own = {"kind": "obs", "ref": "1", "text": "PARENT text"}
    dup = {"kind": "obs", "ref": "1", "text": "CHILD text"}
    node = {"evidence": [own], "children": ["n:kid"]}
    ev = P.judge_evidence(node, {"n:kid": {"evidence": [dup]}})
    assert ev == [own], "a child copy must not replace the parent's own text for the same kind:ref"


def test_judge_evidence_is_the_own_pack_for_a_leafless_node_and_tolerates_a_missing_child():
    own = [{"kind": "obs", "ref": "1", "text": "t"}]
    assert P.judge_evidence({"evidence": own}) == own
    assert P.judge_evidence({"evidence": own, "children": ["n:gone"]}, {}) == own
    assert P.judge_evidence({"evidence": own, "children": ["n:bare"]},
                            {"n:bare": {"evidence": None}}) == own


def test_run_judge_shows_the_judge_a_cited_child_pack(tmp_path):
    """The measured Defect 47b case: a parent citing only child-pack items scored 0.0 because the
    judge never received the child pack. `validate_sentences` and `published_number_check` already
    accept those citations, so the judge surface was strictly narrower than the writer's."""
    nodes = tmp_path / "nodes.jsonl"
    parent = {
        "node_id": "n:parent", "segment": "capesize", "grain": "year", "period": "2012",
        "evidence": [{"kind": "obs", "ref": "1", "text": "parent pack"}],
        "children": ["n:kid"],
        "sentences": [{"sentence": "demolition rose", "cites": ["chunk:kid1"]}],
        "summary": "demolition rose [chunk:kid1]"}
    kid = {"node_id": "n:kid", "segment": "capesize", "grain": "quarter", "period": "2012-Q1",
           "evidence": [{"kind": "chunk", "ref": "kid1", "text": "demolition rose"}],
           "sentences": [], "summary": ""}
    nodes.write_text(json.dumps(parent) + "\n" + json.dumps(kid) + "\n")
    seen = {}

    def fake_judge(text, ev_arg, **_kw):
        seen["ev"] = ev_arg
        refs = {f"{e['kind']}:{e['ref']}" for e in ev_arg}
        return {"score": 1.0 if "chunk:kid1" in refs else 0.0,
                "verdict": "supported", "why": "ok", "error": None}

    index = {"n:parent": {k: v for k, v in parent.items() if k != "evidence"}}
    out = P.run_judge(index, n=1, seed=1, judge=fake_judge, path=nodes)
    assert [f"{e['kind']}:{e['ref']}" for e in seen["ev"]] == ["obs:1", "chunk:kid1"]
    assert out["faithful_rate"] == 1.0, "a child-pack citation is valid evidence, per Plan:454-455"


def test_run_judge_sample_and_seed_are_unchanged_by_the_evidence_fix(tmp_path):
    """Defect 47b is an evidence field-of-view fix: it must not move the frozen sample or its seed."""
    nodes = tmp_path / "nodes.jsonl"
    rows = []
    for i in range(8):
        rows.append({"node_id": f"n:{i}", "segment": "capesize", "grain": "month", "period": "2026-03",
                     "evidence": [], "sentences": [{"sentence": f"spot {i}", "cites": ["obs:1"]}]})
    nodes.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    index = {r["node_id"]: {k: v for k, v in r.items() if k != "evidence"} for r in rows}
    calls = []

    def fake_judge(text, ev, **_kw):
        calls.append(text)
        return {"score": 1.0, "verdict": "supported", "why": "ok", "error": None}

    before = P.judge_sample(index, n=4, seed=99)
    out = P.run_judge(index, n=4, seed=99, judge=fake_judge, path=nodes)
    assert P.judge_sample(index, n=4, seed=99) == before
    assert out["sampled"] == 4 and out["graded"] == 4
    assert len(calls) == 4, "one judge call per sampled node, no extra sampling"


def test_judge_prompt_admits_claim_and_forecast_evidence():
    """Defect 47b: the judge scored `claim:`-citing lines 0.0 for "citing a forecast claim instead of
    provided evidence chunks". Plan:456 admits `claim_id` as a citation kind, so the prompt must say
    so; it must also keep a changed/reversed NUMBER unsupported (the genuine writer fault)."""
    p = P.JUDGE_PROMPT
    assert "claim:" in p and "claim_id" not in p  # the surfaces are named by their cite prefix
    assert "forecast" in p, "a quoted forecast claim is evidence, not an absence"
    assert "expected to increase" in p
    assert "reversed direction" in p, "a corrupted number/direction must stay unsupported"
    assert "0.5 for partial" in p and "0.0 for unsupported" in p, "scores must not be redefined"


def test_cli_dry_run_returns_zero(db, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "OUT", tmp_path)
    monkeypatch.setattr(P, "NODES", tmp_path / "nodes.jsonl")
    monkeypatch.setattr(P, "INDEX", tmp_path / "index.json")
    monkeypatch.setattr(P, "TREE", tmp_path / "tree.json")
    monkeypatch.setattr(P, "REPORTS", tmp_path / "reports")
    rc = P.main(["--db", str(db), "--months-back", "1", "--segment", "capesize", "--dry"])
    assert rc == 0


# ------------------------------------------------------------------ ledger cost
def test_log_prices_paid_writer_from_usage(monkeypatch, tmp_path):
    """Defect 14: the writer runs on the PAID amd_tokenlab route, so _log must book real cost."""
    import sqlite3

    import runner as R

    ledger = tmp_path / "ledger.sqlite"
    monkeypatch.setattr(R, "LEDGER", ledger)
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)

    usage = {"prompt_tokens": 5310, "completion_tokens": 1169, "cached_tokens": 3840,
             "cost": 0.001087744}
    booked = P._log("p6:cost-probe", "p6_summary", P.WRITER_MODEL, usage)

    assert booked == pytest.approx(0.001087744), "provider-reported measured cost must win"
    con = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT cost_usd, in_tok, cached_tok, out_tok FROM jobs "
                          "WHERE job_key='p6:cost-probe'").fetchone()
    finally:
        con.close()
    assert row is not None
    assert row[0] == pytest.approx(0.001087744)
    assert (row[1], row[2], row[3]) == (5310, 3840, 1169)


def test_log_prices_writer_from_config_tariff_without_measured_cost(monkeypatch, tmp_path):
    """No provider-reported cost: fall back to the config tariff, cache-aware, never silently 0."""
    import sqlite3

    import runner as R

    ledger = tmp_path / "ledger.sqlite"
    monkeypatch.setattr(R, "LEDGER", ledger)
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)

    usage = {"prompt_tokens": 1_000_000, "completion_tokens": 1_000_000, "cached_tokens": 0}
    booked = P._log("p6:tariff-probe", "p6_summary", P.WRITER_MODEL, usage)

    spec = R.price_table()[P.WRITER_MODEL]
    expected = (1_000_000 * spec["in"] + 1_000_000 * spec["out"]) / 1e6
    assert booked == pytest.approx(expected)
    assert booked > 0.0, "a paid writer must never book 0.0 when usage and a tariff exist"
    con = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
    try:
        got = con.execute("SELECT cost_usd FROM jobs WHERE job_key='p6:tariff-probe'").fetchone()[0]
    finally:
        con.close()
    assert got == pytest.approx(expected)


def test_log_keeps_explicit_zero_for_free_judge(monkeypatch, tmp_path):
    """Explicit 0.0 is still honoured (any genuinely free route), not silently re-priced."""
    import sqlite3

    import runner as R

    ledger = tmp_path / "ledger.sqlite"
    monkeypatch.setattr(R, "LEDGER", ledger)
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)

    booked = P._log("p6judge:free-probe", "p6_judge", "openai/gpt-oss-120b",
                    {"prompt_tokens": 900, "completion_tokens": 40}, 0.0)
    assert booked == 0.0
    con = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
    try:
        got = con.execute("SELECT cost_usd FROM jobs WHERE job_key='p6judge:free-probe'").fetchone()[0]
    finally:
        con.close()
    assert got == 0.0


def test_log_leaves_an_unpriceable_call_unmeasured_not_zero(monkeypatch, tmp_path):
    """Defect 17/21 class: no usage block / a null tariff must book NULL, never a measured 0.0."""
    import sqlite3

    import runner as R

    ledger = tmp_path / "ledger.sqlite"
    monkeypatch.setattr(R, "LEDGER", ledger)
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)

    # no usage at all: nothing to price, so nothing may be invented
    assert P._log("p6:unmeasured-probe", "p6_summary", P.WRITER_MODEL, {}) is None
    # tariff still `null` in kb/config.yaml (measured in P-1) => unknown price, not free
    assert P._log("p6:null-price-probe", "p6_summary", "deepseek-v4-flash",
                  {"prompt_tokens": 500, "completion_tokens": 50}) is None
    con = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT job_key, cost_usd FROM jobs ORDER BY job_key").fetchall()
    finally:
        con.close()
    assert [r[0] for r in rows] == ["p6:null-price-probe", "p6:unmeasured-probe"]
    assert all(r[1] is None for r in rows), f"unmeasured rows must stay NULL, got {rows}"
    # phase_spend_usd() must report UNMEASURED rather than an omission of those two rows
    monkeypatch.setattr(R, "spent_exact", lambda passes=None, prefix=None: None)
    assert P.phase_spend_usd() is None


# ------------------------------------------------------------------ judge score trust
def test_clamp_score_rejects_unusable_judge_scores():
    """Defect 17/22: a judge score outside [0, 1] (or non-numeric) must never be graded."""
    assert P.clamp_score(0.75) == 0.75
    assert P.clamp_score(1) == 1.0
    assert P.clamp_score(0.0) == 0.0
    assert P.clamp_score(3) is None, "an off-scale score is a failed read, never a coerced 1.0"
    assert P.clamp_score(-0.4) is None, "an off-scale score is never a coerced 0.0"
    assert P.clamp_score(None) is None
    assert P.clamp_score("0.9") is None, "a stringified number is not a usable score"
    assert P.clamp_score(True) is None, "bool is an int subclass but not a judge score"
    assert P.clamp_score(float("nan")) is None
    assert P.clamp_score(float("inf")) is None, "min(1.0, inf) is 1.0 -- a fabricated perfect grade"
    assert P.clamp_score(float("-inf")) is None


def _judge_stub(monkeypatch, replies):
    """Feed judge_node a scripted reply per attempt and capture the pass it books."""
    seen = []

    def fake_chat(model, msgs, **_kw):
        seen.append(model)
        text = replies[min(len(seen) - 1, len(replies) - 1)]
        return {"choices": [{"message": {"content": text}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(P, "_log", lambda *a, **k: 0.0)
    return seen


def test_judge_node_rejects_inflated_score(monkeypatch):
    """A `"score": 3` reply is an unusable read: retried, then left UNGRADED (Defect 22).

    This test used to assert `out["score"] == 1.0` ("clamped"), which cemented the defect: clamping
    `3` to a perfect `1.0` lets the judge inflate `faithful_rate` past the 0.95 P6 gate that this
    very module names in its `clamp_score` docstring. A score off the declared scale means the read
    failed, so the row must land in `ungraded` -- exactly like the missing-score case below.
    """
    _judge_stub(monkeypatch, ['{"verdict": "supported", "score": 3, "why": "x"}'])
    out = P.judge_node("spot was 5 [obs:1]", [], retries=2)
    assert out["score"] is None, "an off-scale score must not be coerced into a graded 1.0"
    assert out["error"] is not None and out["error"].startswith("bad_score"), out


def test_judge_node_does_not_silently_grade_a_missing_score(monkeypatch):
    """Defect 21: a JSON reply without a usable score must be retried, then left UNGRADED (None).

    This test used to assert `out["score"] == 0.0`, which cemented the bug: `run_judge` classifies
    ungraded rows by `score is None`, so a 0.0 was booked as a *graded* zero and the outage never
    reached `ungraded`.
    """
    _judge_stub(monkeypatch, ['{"verdict": "supported", "why": "no score here"}'])
    out = P.judge_node("spot was 5 [obs:1]", [], retries=2)
    assert out["score"] is None, "an exhausted judge must not be graded 0.0"
    assert out["verdict"] is None
    assert out["error"] is not None and out["error"].startswith("bad_score"), out


def test_judge_node_returns_none_after_a_dead_judge(monkeypatch):
    """Defect 21: a raising judge must return score=None so `run_judge` counts the row ungraded."""
    def dead_chat(model, msgs, **_kw):
        raise RuntimeError("429 rate limited")

    monkeypatch.setattr(P, "chat", dead_chat)
    monkeypatch.setattr(P.time, "sleep", lambda _s: None)
    out = P.judge_node("spot was 5 [obs:1]", [], retries=2)
    assert out["score"] is None, out
    assert "429" in (out["error"] or ""), out


def test_a_dead_judge_is_reported_as_ungraded_not_as_unfaithful(monkeypatch, tmp_path):
    """Defect 21 end to end: the producer, the classifier and the gate must agree on ONE sentinel.

    The old contract had a producer emitting 0.0 and a classifier testing for None, so a judge that
    never answered produced `graded=sampled, ungraded=0, ungraded_errors=[]` -- a fabricated benign
    zero -- and the gate failed only via `faithful_rate 0.0`, i.e. it blamed the writer.
    """
    nodes = tmp_path / "nodes.jsonl"
    rows = [{"node_id": f"n:{i}", "segment": "capesize", "grain": "month", "period": "2026-03",
             "evidence": [], "sentences": [{"sentence": f"spot was {i}", "cites": ["obs:1"]}]}
            for i in range(4)]
    nodes.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    index = {r["node_id"]: {k: v for k, v in r.items() if k != "evidence"} for r in rows}

    def dead_chat(model, msgs, **_kw):
        raise RuntimeError("429 rate limited")

    monkeypatch.setattr(P, "chat", dead_chat)
    monkeypatch.setattr(P.time, "sleep", lambda _s: None)
    out = P.run_judge(index, n=4, seed=1,
                      judge=lambda text, ev, **_kw: P.judge_node(text, ev, retries=2), path=nodes)

    assert out["sampled"] == 4, out
    assert out["graded"] == 0, "nothing was graded, so nothing may be counted as a grade"
    assert out["ungraded"] == out["sampled"] == 4
    assert out["ungraded_rate"] == 1.0
    assert out["mean_score"] is None and out["faithful_rate"] is None, \
        "no graded row means no mean; 0.0 would read as unfaithfulness"
    assert out["ungraded_errors"] and all("429" in e for e in out["ungraded_errors"]), out

    build = {"counts": {"leaves": 4, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 4, "dropped": 0}, "wall_seconds": 1.0}
    rep = P.build_report(index, build, out)
    assert rep["gate_passed"] is False, "a dead judge must fail the P6 gate"
    assert rep["judge"]["ungraded"] == 4 and rep["judge"]["faithful_rate"] is None


def test_run_judge_reports_none_when_it_grades_nothing(tmp_path):
    """Defect 21 corollary: `if scores else 0.0` faked a `faithful_rate 0.0` out of an empty run."""
    nodes = tmp_path / "nodes.jsonl"
    rec = {"node_id": "n:0", "segment": "capesize", "grain": "month", "period": "2026-03",
           "evidence": [], "sentences": [{"sentence": "spot was 5", "cites": ["obs:1"]}]}
    nodes.write_text(json.dumps(rec) + "\n")
    index = {"n:0": {k: v for k, v in rec.items() if k != "evidence"}}
    out = P.run_judge(index, n=1, seed=1,
                      judge=lambda text, ev, **_kw: {"score": None, "verdict": None,
                                                     "why": None, "error": "bad_score:None"},
                      path=nodes)
    assert out["graded"] == 0 and out["ungraded"] == 1
    assert out["mean_score"] is None and out["faithful_rate"] is None
    assert out["ungraded_rate"] == 1.0


def test_judge_node_falls_back_to_the_fallback_model_on_bad_score(monkeypatch):
    seen = _judge_stub(monkeypatch, ['{"score": "high", "verdict": "supported"}',
                                     '{"score": 0.9, "verdict": "supported"}'])
    out = P.judge_node("spot was 5 [obs:1]", [], retries=2)
    assert out["score"] == 0.9
    assert seen[0] == P.JUDGE_MODEL and seen[1] == P.JUDGE_FALLBACK_MODEL


def test_run_judge_counts_ungraded_rows(monkeypatch, tmp_path):
    """Defect 17: an unanswered row used to vanish, so a half-dead judge scored 1.0."""
    nodes = tmp_path / "nodes.jsonl"
    rows = []
    for i in range(4):
        rows.append({"node_id": f"n:{i}", "segment": "capesize", "grain": "month",
                     "period": "2026-03", "evidence": [],
                     "sentences": [{"sentence": f"spot was {i}", "cites": ["obs:1"]}]})
    nodes.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    def fake_judge(text, ev, **_kw):
        good = "spot was 0" in text
        return {"score": 1.0 if good else None, "verdict": "supported" if good else None,
                "why": "x", "error": None if good else "bad_score:None"}

    index = {r["node_id"]: {k: v for k, v in r.items() if k != "evidence"} for r in rows}
    out = P.run_judge(index, n=4, seed=1, judge=fake_judge, path=nodes)
    assert out["sampled"] == 4 and out["graded"] == 1 and out["ungraded"] == 3
    assert out["ungraded_rate"] == 0.75
    assert out["faithful_rate"] == 1.0, "rate is over the graded rows only; ungraded is reported apart"
    assert any("bad_score" in e for e in out["ungraded_errors"])

    build = {"counts": {"leaves": 4, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 4, "dropped": 0}, "wall_seconds": 1.0}
    rep = P.build_report(index, build, out)
    assert rep["gate_passed"] is False, "ungraded rows must block the P6 gate"


def test_build_report_reports_measured_spend_not_a_literal_zero(monkeypatch, tmp_path):
    """Defect 17: `spend_usd` was hardcoded 0.0 while both P6 routes are PAID (Defect 14 class)."""
    import runner as R

    ledger = tmp_path / "ledger.sqlite"
    monkeypatch.setattr(R, "LEDGER", ledger)
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)
    P._log("p6:spend-probe", "p6_judge", P.JUDGE_MODEL,
           {"prompt_tokens": 1_000_000, "completion_tokens": 0})

    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    build = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0}, "wall_seconds": 1.0}
    rep = P.build_report(index, build, {"sampled": 1, "graded": 1, "ungraded": 0,
                                        "faithful_rate": 0.99})
    spec = R.price_table()[P.JUDGE_MODEL]
    assert rep["spend_usd"] == pytest.approx(1_000_000 * spec["in"] / 1e6)
    assert rep["spend_usd"] > 0.0, "a PAID phase must not report a hardcoded 0.0 spend"
    assert "$" in P._md(rep)


def test_build_report_spend_is_none_not_zero_when_ledger_unreadable(monkeypatch):
    monkeypatch.setattr(P, "phase_spend_usd", lambda: None)
    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    build = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0}, "wall_seconds": 1.0}
    rep = P.build_report(index, build, None)
    assert rep["spend_usd"] is None
    md = P._md(rep)
    assert "UNMEASURED" in md and "0.0000" not in md


def test_build_report_marks_for_a_real_tiny_spend_are_visible(monkeypatch):
    """Defect-17 class, third instance: P6's whole phase spend renders as `$0.00001`, not `$0.0000`.

    P6's real tracked spend is on the order of $0.000013. A fixed `:.4f` printed that as the exact
    string reserved for a measured zero, so the owner read "free" for a paid phase. The renderer must
    widen the decimals rather than flatten a real amount into the zero claim.
    """
    monkeypatch.setattr(P, "phase_spend_usd", lambda: 1.3e-05)
    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    build = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0}, "wall_seconds": 1.0}
    rep = P.build_report(index, build, {"sampled": 1, "graded": 1, "ungraded": 0,
                                        "faithful_rate": 0.99})
    line = [ln for ln in P._md(rep).splitlines() if ln.startswith("- spend")][0]
    assert "$0.00001" in line, line
    assert "$0.0000," not in line, "a real spend must not read as measured zero"
    # A genuine measured zero keeps its own, different rendering.
    monkeypatch.setattr(P, "phase_spend_usd", lambda: 0.0)
    rep0 = P.build_report(index, build, {"sampled": 1, "graded": 1, "ungraded": 0,
                                         "faithful_rate": 0.99})
    line0 = [ln for ln in P._md(rep0).splitlines() if ln.startswith("- spend")][0]
    assert "$0.0000," in line0 and line0 != line


# ------------------------------------------------------------------ ledger keying (Defect 18)
def _scratch_ledger(monkeypatch, tmp_path):
    """Point the real `runner` ledger at a scratch file so `P._log` writes for real."""
    import runner as R

    ledger = tmp_path / "ledger.sqlite"
    monkeypatch.setattr(R, "LEDGER", ledger)
    monkeypatch.setattr(R, "_SCHEMA_INIT", False)
    return ledger


def _judge_rows(ledger, pass_name="p6_judge"):
    import sqlite3

    con = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
    try:
        return con.execute("SELECT job_key, model, cost_usd FROM jobs WHERE pass=?",
                           [pass_name]).fetchall()
    finally:
        con.close()


def test_judge_retry_attempts_each_book_a_separate_row(monkeypatch, tmp_path):
    """Defect 18: key was sha256(summary) alone, so the retry's upsert erased the first paid call."""
    import runner as R

    ledger = _scratch_ledger(monkeypatch, tmp_path)
    seen = []

    def fake_chat(model, msgs, **_kw):
        seen.append(model)
        txt = ('{"verdict": "supported", "why": "no score here"}' if len(seen) == 1
               else '{"score": 0.9, "verdict": "supported", "why": "ok"}')
        return {"choices": [{"message": {"content": txt}}],
                "usage": {"prompt_tokens": 216, "completion_tokens": 39}}

    monkeypatch.setattr(P, "chat", fake_chat)
    out = P.judge_node("spot was 5 [obs:1]",
                       [{"kind": "chunk", "ref": "t#1", "text": "spot was 5"}], retries=2)
    assert out["score"] == 0.9 and out["error"] is None
    assert seen == [P.JUDGE_MODEL, P.JUDGE_FALLBACK_MODEL], "second attempt is the fallback judge"

    rows = _judge_rows(ledger)
    assert len(rows) == 2, rows
    assert len({r[0] for r in rows}) == 2, "one key per paid attempt"
    assert {r[1] for r in rows} == {P.JUDGE_MODEL, P.JUDGE_FALLBACK_MODEL}
    assert all(r[2] > 0.0 for r in rows), "both attempts are paid and must stay visible"
    assert R.spent(passes=["p6_judge"]) == pytest.approx(sum(r[2] for r in rows))


def test_distinct_summaries_sharing_a_summary_text_key_stay_separate(monkeypatch, tmp_path):
    """The old key hashed only the summary, so the same sentence on other evidence collided."""
    ledger = _scratch_ledger(monkeypatch, tmp_path)

    def fake_chat(model, msgs, **_kw):
        return {"choices": [{"message": {"content": '{"score": 1.0, "verdict": "supported"}'}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10}}

    monkeypatch.setattr(P, "chat", fake_chat)
    same = "spot was 5 in March."
    P.judge_node(same, [{"kind": "chunk", "ref": "a#1", "text": "spot was 5"}])
    P.judge_node(same, [{"kind": "chunk", "ref": "b#9", "text": "spot was 5"}])

    rows = _judge_rows(ledger)
    assert len(rows) == 2, rows
    assert len({r[0] for r in rows}) == 2, "evidence must be part of the key"


def test_write_node_retries_book_one_row_per_paid_attempt(monkeypatch, tmp_path):
    """A blank writer reply is retried; both paid calls must survive in the ledger."""
    import runner as R

    ledger = _scratch_ledger(monkeypatch, tmp_path)
    n = {"i": 0}

    def fake_chat(model, msgs, **_kw):
        n["i"] += 1
        return {"choices": [{"message": {"content": "" if n["i"] == 1 else "spot was 5."}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20}}

    monkeypatch.setattr(P, "chat", fake_chat)
    res = P.write_node([{"role": "user", "content": "hi"}], job_key="p6:test-node", retries=2)
    assert res["status"] == "ok" and n["i"] == 2

    rows = _judge_rows(ledger, "p6_summary")
    assert len(rows) == 2, rows
    assert len({r[0] for r in rows}) == 2, "the retry must not upsert over the first attempt"
    assert all(r[2] > 0.0 for r in rows)
    assert R.spent(passes=["p6_summary"]) == pytest.approx(sum(r[2] for r in rows))


def test_write_node_keeps_one_row_when_the_first_attempt_succeeds(monkeypatch, tmp_path):
    """No retry: keying must stay stable so a cached/re-run node reuses its row."""
    ledger = _scratch_ledger(monkeypatch, tmp_path)

    def fake_chat(model, msgs, **_kw):
        return {"choices": [{"message": {"content": "spot was 5."}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20}}

    monkeypatch.setattr(P, "chat", fake_chat)
    P.write_node([{"role": "user", "content": "hi"}], job_key="p6:stable", retries=2)
    P.write_node([{"role": "user", "content": "hi"}], job_key="p6:stable", retries=2)

    rows = _judge_rows(ledger, "p6_summary")
    assert len(rows) == 1, rows
    assert rows[0][0] == "p6:stable"


# ------------------------------------------------ Defect 35 (limb 3): unguarded numeric paths
BIG = float("1" + "0" * 400)


def test_unreadable_token_counts_and_cost_are_unmeasured_not_raised_or_fabricated(monkeypatch, tmp_path):
    """Defect 35 limb 3: the ledger write trusted the provider payload.

    `int(usage.get("prompt_tokens") or 0)` raised `ValueError` on a string count (losing the row and
    the measured cost with it); `float(cost)` raised on a non-numeric provider value and passed
    `inf` through to the ledger as fabricated phase spend. An unreadable reading is UNMEASURED
    (SQL NULL), the row is still written, and a genuine `0`/`0.0` stays a measured zero.
    """
    import sqlite3

    ledger = _scratch_ledger(monkeypatch, tmp_path)

    # a poisoned usage block with a measured provider cost: the cost must survive
    assert P._log("p6:poisoned-tok", "p6_summary", P.WRITER_MODEL,
                  {"prompt_tokens": "many", "cached_tokens": BIG, "completion_tokens": True,
                   "cost": 0.002}) == pytest.approx(0.002)
    # a non-numeric provider cost: UNMEASURED, never 0.0 and never a raise
    assert P._log("p6:poisoned-cost", "p6_summary", P.WRITER_MODEL,
                  {"prompt_tokens": 10, "completion_tokens": 2}, cost="free") is None
    assert P._log("p6:inf-cost", "p6_summary", P.WRITER_MODEL,
                  {"prompt_tokens": 10, "completion_tokens": 2}, cost=BIG) is None
    # a genuine zero and a genuine whole count are measurements, not unmeasured
    assert P._log("p6:zero", "p6_summary", P.WRITER_MODEL,
                  {"prompt_tokens": 0, "cached_tokens": 0, "completion_tokens": 0},
                  cost=0.0) == 0.0

    con = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
    try:
        rows = {r[0]: r[1:] for r in con.execute(
            "SELECT job_key, in_tok, cached_tok, out_tok, cost_usd FROM jobs").fetchall()}
    finally:
        con.close()
    assert rows["p6:poisoned-tok"] == (None, None, None, pytest.approx(0.002))
    assert rows["p6:poisoned-cost"][3] is None
    assert rows["p6:inf-cost"][3] is None
    assert rows["p6:zero"] == (0, 0, 0, 0.0)


def test_count_reads_a_true_finite_whole_number_or_unmeasured():
    assert P._count(BIG) is None and P._count(float("inf")) is None and P._count(True) is None
    assert P._count("7") is None and P._count(None) is None and P._count(2.5) is None
    assert P._count(7.0) == 7 and P._count(0) == 0


def test_render_guard_never_prints_none_or_inf_as_a_measurement():
    assert P._r(None) == "UNMEASURED" and P._r(BIG) == "UNMEASURED"
    assert P._r(True) == "UNMEASURED" and P._r("0.5") == "UNMEASURED"
    assert P._r(0.98) == "0.98" and P._r(0) == "0"
    assert P._r(None, unmeasured="n/a") == "n/a"


def test_md_renders_an_ungraded_or_unreadable_judge_as_unmeasured(monkeypatch, tmp_path):
    """The markdown renderer interpolated report fields raw, printing literal `None`/`inf`."""
    monkeypatch.setattr(P, "phase_spend_usd", lambda: None)
    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    build = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0}, "wall_seconds": BIG}
    rep = P.build_report(index, build, {"faithful_rate": BIG, "sampled": None, "mean_score": None})
    md = P._md(rep)
    assert "None" not in md and "inf" not in md.lower()
    assert "UNMEASURED" in md


def test_json_safe_and_the_p6_writers_keep_the_artefact_strict_json(db, monkeypatch, tmp_path):
    """Defect 35 limb 3, end-to-end: `default=str` does not sanitise a native non-finite float.

    `json.dumps` emits the non-standard `Infinity`/`NaN` tokens for a raw float, so P6.json was not
    parseable by any strict reader. Only the recursive sanitiser (a poison field -> `null`) survives.
    """
    safe = P._json_safe({"faithful_rate": BIG, "nested": [float("nan"), {"x": "inf"}]})
    text = json.dumps(safe, default=str)
    assert "Infinity" not in text and "NaN" not in text
    assert safe["faithful_rate"] is None and safe["nested"][0] is None
    assert safe["nested"][1]["x"] == "inf"  # a string reading is data, left alone

    monkeypatch.setattr(P, "REPORTS", tmp_path)
    monkeypatch.setattr(P, "phase_spend_usd", lambda: None)
    index = {"n:a": {"grain": "month", "segment": "capesize", "period": "2026-03", "input_hash": "x",
                     "summary": "s [obs:1]", "sentences": [{"sentence": "s", "cites": ["obs:1"]}]}}
    build = {"counts": {"leaves": 1, "parents_q": 0, "parents_y": 0, "cached": 0, "empty": 0,
                        "sentences": 1, "dropped": 0}, "wall_seconds": BIG, "sample_nodes": []}
    monkeypatch.setattr(P, "build_tree", lambda *a, **k: build)
    monkeypatch.setattr(P, "load_index", lambda: index)
    rc = P.main(["--report", "--db", str(db)])
    assert rc in (0, 1)
    text = (tmp_path / "P6.json").read_text(encoding="utf-8")
    assert "Infinity" not in text and "NaN" not in text
    assert json.loads(text)["wall_seconds"] is None
    assert "UNMEASURED" in (tmp_path / "P6.md").read_text(encoding="utf-8")

