"""Tests for kb/p7_analyst.py — analyst mode indicators, judgment contract, backtest."""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

KB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KB))

import p7_analyst as P  # noqa: E402
import money as M  # noqa: E402


# --------------------------------------------------------------------------- fixtures
def make_db(path: Path) -> None:
    con = duckdb.connect(str(path))
    con.execute("""CREATE TABLE document (doc_id VARCHAR PRIMARY KEY, path VARCHAR, publisher_id VARCHAR,
                   doc_type VARCHAR, published_at DATE)""")
    con.execute("""CREATE TABLE chunk (chunk_id VARCHAR PRIMARY KEY, doc_id VARCHAR, body VARCHAR,
                   ord INTEGER)""")
    con.execute("""CREATE TABLE series (series_id VARCHAR PRIMARY KEY, name VARCHAR, unit VARCHAR,
                   definition JSON)""")
    con.execute("""CREATE TABLE observation (obs_id BIGINT, series_id VARCHAR, period_from DATE,
                   period_to DATE, value DOUBLE, unit VARCHAR, doc_id VARCHAR)""")
    con.execute("""CREATE TABLE transaction (txn_id VARCHAR, kind VARCHAR, vessel_id VARCHAR,
                   counterparties JSON, date_from DATE, date_to DATE, terms JSON, status VARCHAR)""")
    con.execute("""CREATE TABLE claim (claim_id VARCHAR PRIMARY KEY, kind VARCHAR, subject_ids VARCHAR[],
                   text_printed VARCHAR, horizon VARCHAR, direction VARCHAR, published_at DATE,
                   doc_id VARCHAR, chunk_id VARCHAR, sids INTEGER[], quote VARCHAR,
                   extractor VARCHAR, confidence DOUBLE)""")
    con.execute("""CREATE VIEW v_rate AS SELECT s.name AS route, o.period_from, o.period_to, o.value,
                   o.unit, d.publisher_id AS publisher, o.doc_id, o.obs_id FROM observation o
                   LEFT JOIN series s ON s.series_id = o.series_id
                   LEFT JOIN document d ON d.doc_id = o.doc_id""")
    con.execute("""CREATE VIEW v_sale AS SELECT t.txn_id, t.vessel_id, t.counterparties, t.date_from,
                   t.date_to, json_extract(t.terms, '$.price') AS price,
                   json_extract_string(t.terms, '$.price_unit') AS price_unit,
                   json_extract_string(t.terms, '$.vessel.name') AS vessel_name, t.status,
                   1 AS mention_count FROM transaction t WHERE t.kind = 'sale'""")
    con.execute("""CREATE VIEW v_newbuilding AS SELECT t.txn_id, t.vessel_id, t.counterparties,
                   t.date_from, t.date_to, json_extract(t.terms, '$.price') AS price,
                   json_extract_string(t.terms, '$.price_unit') AS price_unit,
                   json_extract_string(t.terms, '$.vessel.name') AS vessel_name, t.status,
                   1 AS mention_count FROM transaction t WHERE t.kind = 'newbuild_order'""")
    con.execute("""CREATE VIEW v_demolition AS SELECT t.txn_id, t.vessel_id, t.counterparties,
                   t.date_from, t.date_to, json_extract(t.terms, '$.price') AS price,
                   json_extract_string(t.terms, '$.price_unit') AS price_unit,
                   json_extract_string(t.terms, '$.vessel.name') AS vessel_name, t.status,
                   1 AS mention_count FROM transaction t WHERE t.kind = 'demolition'""")

    con.execute("INSERT INTO document VALUES ('d1','corpus/x.md','broker_a','broker_weekly', DATE '2026-03-06')")
    con.execute("INSERT INTO document VALUES ('d2','corpus/y.md','broker_b','book', DATE '2019-05-01')")
    con.execute("INSERT INTO chunk VALUES ('c1','d2','Old owners buy ships when earnings are terrible.', 1)")
    con.execute("INSERT INTO chunk VALUES ('c2','d2','Asset values peak when orderbook is huge.', 2)")

    con.execute("INSERT INTO series VALUES ('s:cape','Capesize 180k TCE','usd/day','{\"source\":\"baltic\"}')")
    con.execute("INSERT INTO series VALUES ('s:cape2','Capesize 172k TCE','usd/day','{\"source\":\"baltic\"}')")
    # 60 monthly observations 2020-01..2024-12, flat 11,400 usd/day (percentile top)
    obs_id = 101
    for i in range(60):
        y = 2020 + i // 12
        m = 1 + i % 12
        v = 11400.0
        sid = "s:cape" if i % 2 == 0 else "s:cape2"
        con.execute("INSERT INTO observation VALUES (?,?,?,?,?,?,?)",
                    [obs_id, sid, date(y, m, 1), date(y, m, 28), float(v), "usd/day", "d1"])
        obs_id += 1

    # sales: 12 capesize sales, price in millions
    for i in range(12):
        con.execute("INSERT INTO transaction VALUES (?,?,?,?,?,?,?,?)",
                    [f"txn:s{i}", "sale", f"vessel:imo:{i}", "[]", date(2024, 1 + (i % 12), 10),
                     date(2024, 1 + (i % 12), 15),
                     json.dumps({"price": str(20 + i), "price_unit": "usd_m",
                                 "vessel": {"name": "Capesize Star"}}), "active"])
    for i in range(6):
        con.execute("INSERT INTO transaction VALUES (?,?,?,?,?,?,?,?)",
                    [f"txn:n{i}", "newbuild_order", f"vessel:imo:n{i}", "[]",
                     date(2025, 1 + i, 5), date(2025, 1 + i, 9),
                     json.dumps({"price": "60", "price_unit": "usd_m",
                                 "vessel": {"name": "Capesize New"}}), "active"])
    for i in range(4):
        con.execute("INSERT INTO transaction VALUES (?,?,?,?,?,?,?,?)",
                    [f"txn:d{i}", "demolition", f"vessel:imo:d{i}", "[]",
                     date(2025, 10, 1 + i), date(2025, 10, 2 + i),
                     json.dumps({"price": "420", "price_unit": "usd/ldt",
                                 "vessel": {"name": "Capesize Old"}}), "active"])

    con.execute("""INSERT INTO claim VALUES ('c:1','forecast',ARRAY['vessel:imo:1'],'firm','1m','up',
                   DATE '2025-01-15','d1','c1',ARRAY[1],'Capesize rates look firm into Q2.','glm-5.3',0.7)""")
    con.execute("""INSERT INTO claim VALUES ('c:2','forecast',ARRAY['vessel:imo:2'],'weak','1m','down',
                   DATE '2025-02-15','d1','c1',ARRAY[1],'Capesize rates look weak on oversupply.','glm-5.3',0.6)""")
    con.close()


@pytest.fixture()
def db(tmp_path):
    p = tmp_path / "kb.duckdb"
    make_db(p)
    return p


@pytest.fixture()
def con(db):
    c = P.connect(db)
    yield c
    c.close()


def _chat(replies, cost: float = 0.0):
    seq = list(replies)

    def chat(model, messages, max_tokens=400, **kw):
        text = seq.pop(0) if seq else "NOT_ENOUGH_DATA"
        return text, {"prompt_tokens": 10, "completion_tokens": 10}, cost

    return chat


GOOD = ("FACTS: Capesize earnings sit at 11400 usd/day [cite:obs:160].\n"
        "INDICATORS: earnings value 11400 percentile 1.0 [cite:obs:160]; "
        "asset_pe pe_years 6.128 [cite:txn:s11].\n"
        "JUDGMENT: Judgment: late-cycle, so asset values are vulnerable.\n"
        "CONFIDENCE: 0.6\nCOUNTER_ARGUMENT: Demand could surprise on the upside.")


# --------------------------------------------------------------------------- unit
def test_pct_rank_bounds():
    vals = [float(i) for i in range(20)]
    assert P.pct_rank(vals, 19.0) == 1.0
    assert P.pct_rank(vals, 0.0) == 0.05
    assert P.pct_rank(vals[:5], 1.0) is None           # too short
    assert P.pct_rank(vals, None) is None


def test_segment_terms_and_like():
    assert "capesize" in P.segment_terms("capesize")
    sql, params = P._like_any("vessel_name", ["a", "b"])
    assert sql.count("ILIKE") == 2 and params == ["%a%", "%b%"]


# ------------------------------------------------------------------ Defect 50: suezmax alias
def test_suezmax_alias_covers_corpus_vessel_names_without_bare_suez():
    """Defect 50. The `suezmax` alias must reach the corpus's named suezmax tonnage, but must not
    fall back to a bare `suez` substring: `GDF Suez North Sea` is a utility (no suezmax label) and the
    `FRONT SPARTA / ... / FRONT SUEZ / ...` row is a multi-vessel fleet list, so a bare `suez` would
    admit 10+ non-suezmax names into the asset-pe sale set."""
    terms = P.segment_terms("suezmax")
    for named in ("suez ice", "suez protopia", "suez enchanted", "suez max"):
        assert named in terms, named
    assert "suez" not in terms, "bare 'suez' over-matches GDF Suez North Sea and the FRONT SUEZ row"


def test_suezmax_asset_pe_reaches_priced_corpus_rows(tmp_path):
    """Defect 50, the failing-gate case. P7 rubric attempt 3 abstained `not_enough_data` on A-024
    (suezmax / asset_pe) because `indicator_asset_pe`'s `len(sales) < 5` limb saw only 4 priced rows
    under the literal-only alias. The corpus does carry the tonnage and `v_sale` carries its prices --
    `Suez Protopia | Suezmax | 160,400 DWT | 82.0`, `Suez Ice Supreme | Suezmax | 146,500 DWT | 56.0`,
    `M/T SUEZ ENCHANTED ... note: suezmax` -- so the instrument, not the corpus, was at fault. Prices
    are deliberately extreme (>= 1e6 USD) so the earnings*365 denominator stays tiny, exactly as for
    real suezmax tonnage (pe_years ~ 1e5)."""
    named = [
        ("Suez Protopia", 82.0), ("Suez Protopia", 82.0), ("SUEZ PROTOPIA", 82.0),
        ("Suez Ice Supreme", 56.0), ("SUEZ ICE SUPREME", 57.0), ("Suez Ice Supreme", 56.0),
        ("M/T SUEZ ENCHANTED", 48.0), ("SUEZ ENCHANTED", 48.0), ("SUEZ ENCHANTED", 50.0),
        ("Suezmax Sienna & Cap Felix", 95.0), ("Suezmax Brugge & Brest", 220.0),
        ("Suezmax Sienna", 91.0), ("Suezmax Brest", 210.0),
    ]
    # Namesakes a bare `suez` alias would wrongly admit: a utility and a multi-vessel fleet-list row.
    namesakes = ("GDF Suez North Sea", "FRONT SUEZ")

    p = tmp_path / "kb.duckdb"
    make_db(p)
    w = duckdb.connect(str(p))      # `P.connect` is read-only; seed through a writer first.
    rows = named + [(n, 999.0) for n in namesakes]
    for i, (name, usd_m) in enumerate(rows):
        w.execute("INSERT INTO transaction VALUES (?,?,?,?,?,?,?,?)",
                  [f"txn:sz{i}", "sale", f"vessel:imo:sz{i}", "[]", date(2026, 3, 1),
                   date(2026, 3, 5),
                   json.dumps({"price": str(usd_m), "price_unit": "usd_m",
                               "vessel": {"name": name}}), "active"])
    # Control: the literal-only alias this defect was about reaches too few rows to clear the
    # `len(sales) < 5` floor, which is precisely why the arm abstained.
    literal = w.execute(
        "SELECT count(*) FROM v_sale WHERE vessel_name ILIKE '%suezmax%'").fetchone()[0]
    assert literal < 5, literal
    w.close()

    c = P.connect(p)
    try:
        earn = {"name": "earnings", "status": "ok", "value": 1.3, "cites": ["obs:sz"]}
        pe = P.indicator_asset_pe(c, "suezmax", date(2026, 12, 1), earn)

        assert pe["status"] == "ok", pe
        assert pe["n"] == len(named), pe
        expected = P.median([p * 1e6 for _n, p in named])
        assert pe["secondhand_usd"] == pytest.approx(expected, rel=1e-9), pe
        # The namesakes must not have entered the sale set (999m x2 would swamp the median).
        assert pe["secondhand_usd"] < 300e6, pe
        assert pe["pe_years"] > 1.0, pe
        assert len(pe["cites"]) >= 4 and pe["cites"][0].startswith("txn:")

        # And the floor still fails closed for a segment with no priced rows: the repair widened one
        # alias, it did not remove the `len(sales) < 5` guard.
        insufficient = P.indicator_asset_pe(c, "lng", date(2026, 12, 1), earn)
        assert insufficient["status"] == "insufficient"
    finally:
        c.close()


def test_earnings_indicator(con):
    ind = P.indicator_earnings(con, "capesize", date(2026, 1, 1))
    assert ind["status"] == "ok"
    assert ind["percentile"] is not None and 0.0 <= ind["percentile"] <= 1.0
    assert ind["cites"] and ind["cites"][0].startswith("obs:")
    assert ind["n"] >= P.MIN_HISTORY


def test_earnings_insufficient(con):
    ind = P.indicator_earnings(con, "lng", date(2026, 1, 1))
    assert ind["status"] == "insufficient" and ind["cites"] == []


def test_asset_pe_and_spreads(con):
    earn = P.indicator_earnings(con, "capesize", date(2026, 1, 1))
    pe = P.indicator_asset_pe(con, "capesize", date(2026, 1, 1), earn)
    assert pe["status"] == "ok" and pe["pe_years"] > 0
    sp = P.indicator_spreads(con, "capesize", date(2026, 1, 1))
    assert sp["status"] == "ok"
    assert sp["newbuild_usd"] == pytest.approx(60e6, rel=1e-6)
    assert sp["secondhand_minus_newbuild_usd"] < 0     # secondhand 25.5m vs newbuild 60m
    assert sp["n_demolition"] == 4


def test_orderbook_scrapping_sentiment(con):
    ob = P.indicator_orderbook(con, "capesize", date(2026, 1, 1))
    assert ob["status"] == "ok" and ob["orders_last_12m"] >= 1
    sc = P.indicator_scrapping(con, "capesize", date(2026, 1, 1))
    assert sc["status"] == "ok" and sc["demolitions_last_12m"] >= 4
    se = P.indicator_sentiment(con, "capesize", date(2025, 4, 1))
    assert se["status"] == "ok" and se["up"] == 1 and se["down"] == 1 and se["net"] == 0.0


def test_indicators_bundle_and_valuation_label(con):
    bundle = P.indicators(con, "capesize", date(2026, 1, 1))
    assert bundle["ok"] >= 4 and bundle["cites"]
    val = P.valuation_label(bundle)
    assert isinstance(val, str) and val


def test_forecast_ledger_scores_publishers(con):
    led = P.forecast_ledger(con, "capesize", date(2026, 1, 1))
    assert led["status"] in ("ok", "thin")
    for p in led["publishers"]:
        assert p["scored"] >= 3 and 0.0 <= p["hit_rate"] <= 1.0


def test_book_rules_use_search(monkeypatch, con):
    def fake_search(query, filters=None, k=20, con=None):
        return {"results": [{"chunk_id": "c1", "path": "corpus/y.md", "snippet": "old owners buy ships"}]}

    monkeypatch.setattr(P.T, "search", fake_search)
    rules = P.book_rules(con, "capesize")
    assert rules and rules[0]["cite"] == "chunk:c1" and rules[0]["topic"] in P.BOOK_QUERIES


def test_parse_analyst_sections_and_channel():
    parsed = P.parse_analyst(GOOD)
    assert parsed["status"] == "ok" and parsed["confidence"] == 0.6
    assert parsed["counter_argument"].startswith("Demand")
    assert [s["part"] for s in parsed["sentences"]].count("judgment") == 1
    assert P.parse_analyst("no data here")["status"] == "malformed"
    assert P.parse_analyst("NOT_ENOUGH_DATA")["status"] == "not_enough_data"


def test_parse_analyst_rejects_an_off_scale_confidence():
    """Defect 22: the prompt declares `CONFIDENCE: <0-1>`, so an off-scale read is a failed read.

    `max(0.0, min(1.0, ...))` coerced `CONFIDENCE: 3` to 1.0 and `CONFIDENCE: nan` to 1.0
    (`min(1.0, nan)` is 1.0), and neither raised, so the `except (ValueError, IndexError)` arm never
    fired. Unusable confidence -> `None` -> the record is `malformed`, never a confident answer.
    """
    for bad in ("3", "-0.4", "nan", "inf", "-inf", "1e400"):
        txt = GOOD.replace("CONFIDENCE: 0.6", f"CONFIDENCE: {bad}")
        parsed = P.parse_analyst(txt)
        assert parsed["confidence"] is None, bad
        assert parsed["status"] == "malformed", bad
    # A genuine edge of the declared scale stays usable.
    assert P.parse_analyst(GOOD.replace("CONFIDENCE: 0.6", "CONFIDENCE: 1.0"))["confidence"] == 1.0
    assert P.parse_analyst(GOOD.replace("CONFIDENCE: 0.6", "CONFIDENCE: 0.0"))["confidence"] == 0.0


def test_parse_analyst_recovers_an_inline_confidence():
    """Defect 43 (measured, 2026-11-17): the prompt told the writer to put `CONFIDENCE: <0-1>` inside
    a JUDGMENT sentence while the format block showed it on its own line, and the parser only accepted
    a label at the start of a line. A fully compliant answer therefore parsed `confidence None` ->
    `malformed` -> escalation on 28/30 rubric questions. The inline read is now recovered, and it is
    still a *read*: an absent or off-scale value stays `None` and the record stays `malformed`.
    """
    inline = GOOD.replace("CONFIDENCE: 0.6\n", "").replace(
        "vulnerable.", "vulnerable. CONFIDENCE: 0.6")
    parsed = P.parse_analyst(inline)
    assert parsed["confidence"] == 0.6, inline
    assert "CONFIDENCE" not in parsed["judgment"]
    assert parsed["status"] == "ok"
    # An off-scale inline read is still a failed read, never coerced.
    bad = inline.replace("CONFIDENCE: 0.6", "CONFIDENCE: nan")
    assert P.parse_analyst(bad)["confidence"] is None
    assert P.parse_analyst(bad)["status"] == "malformed"


def test_parse_analyst_recovers_an_inline_counter_argument():
    inline = GOOD.replace("\nCOUNTER_ARGUMENT: Demand could surprise on the upside.", "").replace(
        "vulnerable.", "vulnerable. COUNTER_ARGUMENT: Demand could surprise on the upside.")
    parsed = P.parse_analyst(inline)
    assert parsed["counter_argument"] == "Demand could surprise on the upside."
    assert parsed["status"] == "ok"


def test_a_truncated_writer_answer_is_reported_as_truncated_not_as_a_refusal():
    """Defect 43: the glm-5.3 escalation hit exactly its output cap on 12 recorded calls and lost
    `COUNTER_ARGUMENT` off the end. Truncated, refused and badly-answered are three different
    conditions; the record must not conflate the first with the other two. Unreadable usage is
    `False` (UNMEASURED), never a claim of truncation.
    """
    assert P.output_truncated({"completion_tokens": 1600}, 1600) is True
    assert P.output_truncated({"completion_tokens": 900}, 900) is True
    assert P.output_truncated({"completion_tokens": 1599}, 1600) is False
    assert P.output_truncated({"completion_tokens": 105}, 900) is False
    assert P.output_truncated({}, 900) is False
    assert P.output_truncated({"completion_tokens": None}, 900) is False
    assert P.output_truncated({"completion_tokens": "abc"}, 900) is False


def test_check_analyst_drops_uncited_and_bad_numbers():
    parsed = P.parse_analyst(GOOD)
    parsed["sentences"].append({"part": "facts", "sentence": "Rates hit 99999 usd/day [cite:obs:160]."})
    parsed["sentences"].append({"part": "facts", "sentence": "Uncited claim about rates."})
    parsed, drops = P.check_analyst(parsed, [11400.0, 1.0, 6.128], resolve=lambda h: True)
    assert drops["no_cite"] == 1
    assert drops["number_not_in_evidence"] == 1
    assert len(parsed["sentences"]) == len(P.parse_analyst(GOOD)["sentences"])


def test_check_analyst_unresolved_cite():
    parsed = {"status": "ok", "sentences": [{"part": "facts", "sentence": "X [cite:obs:999]."}],
              "confidence": 0.5, "counter_argument": "c"}
    parsed, drops = P.check_analyst(parsed, [], resolve=lambda h: False)
    assert drops["cite_unresolved"] == 1 and parsed["status"] == "not_in_data"


def test_evidence_numbers_drops_unreadable_members():
    """Defect 29 twin: this pool is the `have` side of the number contract.

    A present-but-unreadable indicator (`inf`, a 400-digit literal, `true`) used to enter the pool,
    where `abs(v - inf) == inf` made it hostile in both directions: `number_ok(inf, [..])` is True, so
    a pool member nobody could read could *certify* a sentence, and a finite pool member never
    matched a finite claim. Unreadable members must be dropped, not coerced.
    """
    # non-vacuity: the good path is unchanged
    assert P.evidence_numbers({"indicators": [{"a": 1.5, "b": 7}]}) == [1.5, 7.0]
    big = "1" + "0" * 400
    assert P.evidence_numbers({"indicators": [{"a": float("inf"), "b": 5}]}) == [5.0]
    assert P.evidence_numbers({"indicators": [{"a": float("nan"), "b": float("-inf"), "c": 5}]}) \
        == [5.0]
    assert P.evidence_numbers({"indicators": [{"a": True, "b": big, "c": 5}]}) == [5.0]
    assert P.evidence_numbers({"indicators": [{"xs": [1.5, True, float("inf"), big, 7]}]}) \
        == [1.5, 7.0]
    assert P.evidence_numbers({"indicators": [{"a": float("inf")}]}) == []
    # the pool it produces can no longer certify an arbitrary number
    assert P.A.number_ok(float("inf"), P.evidence_numbers(
        {"indicators": [{"a": float("inf")}]})) is False


def test_a_faithful_echo_of_the_shown_evidence_is_not_dropped_as_fabrication():
    """Defect 45: the `have` pool held only indicator values, not what the writer was shown.

    `_evidence_lines` hands the writer `period_to=2021-08-16` and the verbatim BOOK quote, so a writer
    that faithfully echoed its own evidence line had the date token `2021`/`8`/`16` and every quote
    figure counted as fabricated. `check_analyst` then dropped all of its sentences and the run was
    reported as `not_in_data` — the same status as "the corpus holds nothing for this segment".
    """
    inds = {"ok": 1, "indicators": [{"name": "earnings", "status": "ok", "period_to": "2021-08-16",
                                     "value": 1101.0, "n": 500, "cites": ["obs:1"]}]}
    rules = [{"topic": "earnings", "quote": "collapsed from $14,000 to $8,500 per day",
              "cite": "[cite:chunk:1e749d87fa76ad76592e7d17df45521a]"}]
    have = P.shown_numbers(inds, rules, {})
    # every line the writer was handed must be supportable, or the contract is testing its own prompt
    for line in P._evidence_lines(inds, rules, {}):
        assert P.A.numbers_supported(line, have)[0] is True, line
    text = ("FACTS: " + P._evidence_lines(inds, rules, {})[0] + "\n"
            "INDICATORS: " + P._evidence_lines(inds, rules, {})[1] + "\n"
            "JUDGMENT: The view is judgment that earnings are depressed.\n"
            "CONFIDENCE: 0.55\nCOUNTER_ARGUMENT: They may recover.")
    parsed, drops = P.check_analyst(P.parse_analyst(text), have, resolve=lambda h: True)
    assert drops == {"no_cite": 0, "cite_unresolved": 0, "number_not_in_evidence": 0}
    assert parsed["status"] == "ok" and len(parsed["sentences"]) == 3


def test_shown_numbers_reads_evidence_with_cites_stripped_so_hex_ids_do_not_enter_the_pool():
    """Defect 45, symmetric-tightening arm: the pool must not become a bypass.

    `numbers_supported` strips cite handles before tokenising the answer, so a hex id in the pool is
    never a legitimate match — but a writer could still restate an id's digits as a fabricated figure
    and be certified if the `have` side tokenised the handle. The pool reads the evidence text the same
    way the answer is read, so an id contributes nothing while the quote it belongs to still counts.
    """
    inds = {"ok": 1, "indicators": [{"name": "earnings", "status": "ok", "value": 1101.0,
                                     "cites": ["obs:1"]}]}
    rules = [{"topic": "earnings", "quote": "collapsed to $8,500 per day",
              "cite": "[cite:chunk:1e749d87fa76ad76592e7d17df45521a]"}]
    have = P.shown_numbers(inds, rules, {})
    assert 45521.0 not in have and 76592.0 not in have          # hex id digits are not evidence
    assert 8500.0 in have                                       # the quote's figure still is
    assert P.A.numbers_supported("it fell to 45521 a day [cite:obs:1]", have)[0] is False


def test_shown_numbers_still_rejects_a_fabricated_figure_and_an_unreadable_literal():
    """Defect 45 must widen the pool to the shown evidence, not widen it to everything."""
    inds = {"ok": 1, "indicators": [{"name": "earnings", "status": "ok", "value": 1101.0,
                                     "cites": ["obs:1"]}]}
    have = P.shown_numbers(inds, [], {})
    assert P.A.numbers_supported("the value is 1101.0 [cite:obs:1]", have)[0] is True
    assert P.A.numbers_supported("the value is 999.5 [cite:obs:1]", have)[0] is False
    assert P.A.numbers_supported("the value is " + "9" * 400 + " [cite:obs:1]", have)[0] is False


def test_the_evidence_block_is_self_supporting_for_representative_payloads():
    """Defect 45 invariant: `shown_numbers` is derived from `_evidence_lines`, so this must hold for
    every payload the prompt builder can emit — otherwise the contract rejects the very text it printed.

    A date in `period_to`, a ledger hit rate that exists in no indicator key, and a BOOK quote carrying
    a formatted figure are the three shapes that actually broke it. This test pins the invariant instead
    of pinning one fixture, so a future change to `_evidence_lines` that prints a new number without
    widening the pool fails here rather than silently dropping analyst answers at run time.
    """
    cases = [
        ({"ok": 1, "indicators": [{"name": "earnings", "status": "ok", "period_to": "2021-08-16",
                                   "value": 3566.0, "percentile": 0.43, "n": 500,
                                   "median": 12080.0, "cites": ["obs:1"]}]},
         [], {}),
        ({"ok": 1, "indicators": [{"name": "sentiment", "status": "ok", "up": 27, "down": 30,
                                   "net": -0.0526, "window_days": 90, "cites": ["ev:2"]}]},
         [], {}),
        ({"ok": 1, "indicators": [{"name": "earnings", "status": "ok", "value": 1101.0,
                                   "cites": ["obs:1"]}]},
         [{"topic": "earnings", "quote": "rates collapsed from $14,000 to $8,500 per day",
           "cite": "[cite:chunk:1e749d87fa76ad76592e7d17df45521a]"}],
         {"publisher": "TradeWinds", "right": 2, "scored": 3, "hit_rate": 0.333}),
    ]
    for inds, rules, ledger in cases:
        have = P.shown_numbers(inds, rules, ledger)
        lines = P._evidence_lines(inds, rules, ledger)
        assert lines, "fixture must actually produce evidence"
        for line in lines:
            ok, missing = P.A.numbers_supported(line, have)
            assert ok, (line, missing, have)


def test_analyse_separates_an_abstention_from_all_sentences_being_dropped(db, monkeypatch):
    """Defect 45 status arm: one `not_in_data` used to mean two different findings.

    "the writer abstained because the evidence block was thin" and "every sentence the writer produced
    was rejected by the contract filter" are different facts about the pipeline; only the second is a
    statement about the writer, and neither is a statement that the corpus holds nothing.
    """
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat(["NOT_ENOUGH_DATA"]))
    rec = P.analyse("q", "capesize", date(2026, 1, 1), db=db)
    # the writer's own abstention must survive `check_analyst`, not be relabelled as a corpus verdict
    assert rec["status"] == "not_enough_data"
    assert rec["all_sentences_dropped"] is False and rec["no_sentences_parsed"] is False

    fabricated = ("FACTS: Earnings sit at 99999 usd/day [cite:obs:160].\n"
                  "INDICATORS: earnings value 88888 [cite:obs:160].\n"
                  "JUDGMENT: Judgment: the 77777 level is decisive.\n"
                  "CONFIDENCE: 0.6\nCOUNTER_ARGUMENT: Demand could surprise.")
    monkeypatch.setattr(P.A, "_chat", _chat([fabricated]))
    rec2 = P.analyse("q", "capesize", date(2026, 1, 1), db=db)
    assert rec2["all_sentences_dropped"] is True and rec2["no_sentences_parsed"] is False
    assert rec2["status"] == "not_in_data" and rec2["dropped"]["number_not_in_evidence"] == 3


def test_analyse_happy_path(db, monkeypatch):
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD]))
    rec = P.analyse("Where are capesize rates going?", "capesize", date(2026, 1, 1), db=db)
    assert rec["status"] == "ok"
    assert rec["answer"].startswith("FACTS") is False          # rendered body only
    assert "CONFIDENCE: 0.6" in rec["answer"]
    assert rec["judgment"] and rec["counter_argument"]
    assert rec["cites"] and rec["indicators"]["ok"] >= 4
    assert rec["dropped"]["number_not_in_evidence"] == 0


def test_analyse_escalates_on_malformed(db, monkeypatch):
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat(["garbage output", GOOD]))
    rec = P.analyse("q", "capesize", date(2026, 1, 1), db=db)
    assert rec["status"] == "ok" and rec["escalated"] is True
    assert rec["model"] == P.A.ESCALATION_MODEL


def test_analyse_not_in_data_when_thin(db, monkeypatch):
    # Hermetic: `book_rules` -> `T.search` reaches the live reranker, which is flaky by nature
    # (503/429) and made this assertion depend on the network instead of on the code under test.
    monkeypatch.setattr(P.T, "search", lambda *a, **k: {"results": []})
    rec = P.analyse("q", "lng", date(2026, 1, 1), db=db)
    assert rec["status"] == "not_in_data" and rec["answer"] == P.A.NOT_IN_DATA


def test_call_direction_and_score():
    assert P.call_direction("rates look firm into Q2") == "up"
    assert P.call_direction("oversupply may weaken rates") == "down"
    assert P.call_direction("mixed picture") is None
    rows = [{"call": "up", "realised": 0.2}, {"call": "up", "realised": -0.2},
            {"call": "down", "realised": -0.3}, {"call": None, "realised": 0.1}]
    sc = P.score_calls(rows)
    assert sc == {"n": 3, "hits": 2, "hit_rate": 0.6667}


def test_backtest_dates_and_realised(con):
    dates = P.backtest_dates(con, "capesize", 20)
    assert 15 <= len(dates) <= 20 and all(isinstance(d, date) for d in dates)
    d = dates[0]
    mv = P.realised_move(con, "capesize", d)
    assert mv is None or isinstance(mv, float)


def test_run_backtest_scores(db, monkeypatch):
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD] * 40))
    res = P.run_backtest("capesize", 20, db=db)
    assert res["dates"] >= 15 and "hit_rate" in res
    assert res["n"] <= res["dates"]


def test_main_backtest_writes_json(db, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD] * 40))
    out = tmp_path / "bt.json"
    rc = P.main(["--backtest", "--segment", "capesize", "--dates", "20", "--db", str(db),
                 "--out", str(out)])
    assert rc == 0 and out.exists()
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["segment"] == "capesize" and "rows" in payload


def test_run_backtest_reports_the_spend_it_incurred(db, monkeypatch):
    """Defect 19 shape: per-row costs were kept but the backtest reported no total."""
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD] * 40, cost=0.002))
    res = P.run_backtest("capesize", 20, db=db)
    assert res["dates"] >= 15
    assert res["spend_usd"] == pytest.approx(0.002 * res["dates"])
    assert res["spend_usd"] == pytest.approx(sum(r["cost_usd"] for r in res["rows"]))


def test_main_requires_question(monkeypatch):
    with pytest.raises(SystemExit):
        P.main(["--segment", "capesize"])


# --------------------------------------------------------------- tri-state money (Defect 17/21)
def test_an_unpriced_analyst_call_makes_the_record_cost_unmeasured(db, monkeypatch):
    """A call nobody could price must not be recorded as a measured `0.0`."""
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD], cost=None))
    rec = P.analyse("Where are capesize rates going?", "capesize", date(2026, 1, 1), db=db)
    assert rec["status"] == "ok", "the answer is still usable; only its money is unknown"
    assert rec["cost_usd"] is None
    assert M.fmt_usd(rec["cost_usd"]) == "UNMEASURED"


def test_compose_analyst_propagates_an_unmeasured_cost():
    chat = _chat([GOOD], cost=None)
    text, _evidence, cost = P.compose_analyst("q", "capesize", date(2026, 1, 1),
                                              {"indicators": []}, [], {},
                                              P.A.DEFAULT_MODEL, chat=chat)
    assert text
    assert cost is None, "an unpriced compose call is UNMEASURED, not free"


def test_judge_answer_cost_is_unmeasured_when_the_judge_call_cannot_be_priced():
    chat = _chat(['{"score": 0.8}'], cost=None)
    verdict, spent = P.judge_answer_cost("q", {"answer": "a", "indicators": {}}, chat=chat)
    assert verdict, "the verdict still parses"
    assert spent is None, "an unpriceable judge call must stay UNMEASURED, never a measured 0.0"


def test_run_backtest_reports_unmeasured_spend_rather_than_a_partial_sum(db, monkeypatch):
    """Defect 17/19 class: a partially-priced backtest must not report the priced subset as the total."""
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD] * 40, cost=None))
    res = P.run_backtest("capesize", 20, db=db)
    assert res["dates"] >= 15
    assert res["spend_usd"] is None
    assert all(r["cost_usd"] is None for r in res["rows"])
    assert M.fmt_usd(res["spend_usd"]) == "UNMEASURED"


# ------------------------------------------- D1: frozen date count (Defect 40 family, gates.yaml)
def test_backtest_dates_default_is_the_frozen_gate_read():
    """The default date count is the frozen P7 operand, never a private literal.

    Non-vacuity: if `kb/gates.yaml` is readable in this environment the read must be the frozen `20`;
    if it is not, the module must carry `None` (UNMEASURED) rather than a fabricated number.
    """
    import gates as G

    frozen = G.count_threshold("P7", "analyst_backtest_dates")
    assert P.BACKTEST_DATES == frozen
    assert P.BACKTEST_DATES in (20, None), "no invented date count may appear here"
    import inspect

    src = inspect.getsource(P)
    assert "BACKTEST_DATES = G.count_threshold(PHASE, \"analyst_backtest_dates\")" in src


def test_unreadable_frozen_dates_fail_closed_in_main(db, monkeypatch, tmp_path):
    """D1: an unreadable frozen operand must not be graded as a backtest of an invented 20 dates."""
    monkeypatch.setattr(P, "BACKTEST_DATES", None)
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD] * 40))
    out = tmp_path / "bt.json"
    rc = P.main(["--backtest", "--segment", "capesize", "--db", str(db), "--out", str(out)])
    assert rc != 0, "unreadable frozen date count must fail closed"
    # It must not have written a fabricated-pass artefact.
    assert not out.exists() or json.loads(out.read_text(encoding="utf-8"))["dates"] is None


def test_run_backtest_none_dates_is_unmeasured_not_a_pass(db, monkeypatch):
    """`run_backtest(n=None)` reports unmeasured date count, never a 0-date green backtest."""
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD] * 40))
    res = P.run_backtest("capesize", None, db=db)
    assert res["dates"] is None
    assert res["hit_rate"] is None and res["hit_rate_reported"] is False
    assert res["rows"] == []


# ------------------------------------------- D5: fail-closed exit code
def test_main_exit_code_is_fail_closed(monkeypatch, tmp_path):
    """D5: only an EXPLICITLY enumerated success status exits 0; missing/unknown status exits 1."""
    out = tmp_path / "d5.json"
    for res, expected in (({"status": "ok"}, 0),
                          ({"status": "not_in_data"}, 0),
                          ({"status": "not_enough_data"}, 0),
                          ({"status": "malformed"}, 1),
                          ({"status": "unmeasured"}, 1),
                          ({}, 1),
                          ({"status": None}, 1),
                          ({"status": "whatever"}, 1)):
        monkeypatch.setattr(P, "analyse", lambda *a, _r=res, **k: _r)
        rc = P.main(["q", "--segment", "capesize", "--out", str(out)])
        assert rc == expected, (res.get("status"), expected)
    assert out.exists()


# ------------------------------------------- D6: durable artefact path
def test_main_default_out_is_the_path_p7_report_reads(db, monkeypatch, tmp_path, capsys):
    """D6: an implicit `--out` writes the artefact `kb/p7_report.py --backtest` reads by default."""
    assert P.BACKTEST_JSON == P.ROOT / "kb" / "state" / "p7" / "backtest.json"
    dest = tmp_path / "p7" / "backtest.json"
    monkeypatch.setattr(P, "BACKTEST_JSON", dest)
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD] * 40))
    rc = P.main(["--backtest", "--segment", "capesize", "--dates", "20", "--db", str(db)])
    assert rc == 0
    payload = json.loads(dest.read_text(encoding="utf-8"))
    assert payload["segment"] == "capesize" and payload["dates"] >= 15
    # Fixture answers make no up/down call, so no call is scored: the flag must read False, not True.
    assert payload["hit_rate_reported"] is (payload["hit_rate"] is not None and payload["n"] > 0)
    assert payload["hit_rate_reported"] is False
    # stdout JSON is kept as well
    assert json.loads(capsys.readouterr().out)["segment"] == "capesize"


def test_hit_rate_reported_is_false_when_no_call_was_scored(db, monkeypatch):
    """The frozen `analyst_backtest_hit_rate_reported` flag is derived, never defaulted to True."""
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD] * 40))
    res = P.run_backtest("capesize", 20, db=db)
    assert isinstance(res["hit_rate_reported"], bool)
    assert res["hit_rate_reported"] is (res["hit_rate"] is not None and res["n"] > 0)
    # the flag rides the score dict it is derived from, in both directions
    rows = [{"call": "up", "realised": 0.2}, {"call": "up", "realised": -0.1}]
    assert P.score_calls(rows) == {"n": 2, "hits": 1, "hit_rate": 0.5}
    assert P.hit_rate_reported(P.score_calls(rows)) is True
    assert P.hit_rate_reported({"n": 0, "hits": 0, "hit_rate": None}) is False
    assert P.hit_rate_reported({}) is False


def test_the_module_is_actually_runnable_as_the_documented_cli():
    """Defect 40 family: `main()` existed but the `__main__` guard did not.

    `python kb/p7_analyst.py --backtest` therefore exited 0 having run NOTHING and written no
    artefact, so `kb/p7_report.py --backtest` graded `present: False` while the phase looked clean.
    The unit tests all call `P.main([...])` in-process, so a missing guard was structurally invisible
    to them. This asserts the entry point is reachable as a script -- an AST check, not a subprocess,
    because the real `main` would hit the network.
    """
    import ast
    src = (KB / "p7_analyst.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    guards = [n for n in tree.body if isinstance(n, ast.If)
              and "__main__" in ast.unparse(n.test)]
    assert guards, "kb/p7_analyst.py has main() but no `if __name__ == '__main__'` guard"
    body = ast.unparse(guards[0])
    assert "main()" in body, body
    # and the guard must PROPAGATE main's fail-closed verdict, not mask it with a bare 0
    assert "SystemExit" in body or "sys.exit" in body, body


def test_every_kb_entrypoint_with_a_main_is_reachable_as_a_script():
    """The same shape across the phase CLIs: a `main()` without a guard is an unreachable entry point."""
    import ast
    missing = []
    for name in ("p7_analyst", "p7_eval", "p7_report", "p7_discovery", "p7_rubric", "p6_summary",
                 "gold_set", "ask"):
        tree = ast.parse((KB / f"{name}.py").read_text(encoding="utf-8"))
        if not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "main"
                   for n in tree.body):
            continue
        if not any(isinstance(n, ast.If) and "__main__" in ast.unparse(n.test) for n in tree.body):
            missing.append(name)
    assert not missing, f"kb CLIs unreachable as scripts: {missing}"


def test_artefact_carries_writer_and_judge_families(db, monkeypatch):
    """§12.3: the artefact must let a report assert the judge is cross-family, not just claim it."""
    monkeypatch.setattr(P.A, "_resolver", lambda con, cache: (lambda h: True))
    monkeypatch.setattr(P.A, "_chat", _chat([GOOD] * 40))
    res = P.run_backtest("capesize", 20, db=db)
    assert res["model"] == P.A.DEFAULT_MODEL and res["judge_model"] == P.JUDGE_MODEL
    assert res["writer_family"] == "deepseek"
    assert res["judge_family"] == "gemma"
    assert res["judge_family_differs"] is True
    # the single-sourced rule, read the other way round
    fam, differs = P.judge_family(P.A.DEFAULT_MODEL, P.JUDGE_MODEL)
    assert fam == "gemma" and differs is True
    assert P.judge_family("gemma-4-31b", "Gemma-4-31B-IT")[1] is False
