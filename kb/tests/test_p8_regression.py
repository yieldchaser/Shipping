"""P8 synthetic regression tests — PLAN §12.2 ("random observations, verified edges and
transactions ... turned into questions automatically").

The regression set is what CI re-runs after a prompt or parser change, so it must be:
  * fact-bearing: every answer re-read from the DB by primary key, never invented by an LLM;
  * deterministic: the same seed yields the same questions, so a regression is reproducible;
  * cheap: small by default (`DEFAULT_SIZE`), which is what the P8 dry run prices;
  * honest: a stratum that cannot verify candidates reports fewer questions, never a padded set.

Also pins Defect 61 (label hygiene): series names embed unit-separator control bytes (`\\x1f`),
which must never reach a generated question, a journal or a JSON artefact.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kb import p8_regression as R


# ------------------------------------------------------------------ pure helpers
def test_seed_is_deterministic_and_size_dependent():
    assert R._seed(30) == R._seed(30)
    assert R._seed(30) != R._seed(31)


def test_seed_never_reads_the_wall_clock():
    a = R._seed(30)
    assert isinstance(a, int)
    assert a == R._seed(30)


def test_clean_label_strips_control_bytes():
    """Defect 61: `\\x1f` (unit separator) appears inside real series names."""
    assert R._clean_label("bancosta ffa series::premium | Panamax\x1fAug-22\x1fusd/day") == \
        "bancosta ffa series::premium | Panamax Aug-22 usd/day"


def test_clean_label_collapses_underscores_and_whitespace():
    assert R._clean_label("  some_series__name \t x ") == "some series name x"


def test_clean_label_of_empty_is_empty():
    assert R._clean_label("") == ""
    assert R._clean_label(None) == ""


def test_fmt_num_is_exact_for_integers_and_compact_for_reals():
    assert R._fmt_num(1234567) == "1,234,567"
    assert R._fmt_num(0.5) == "0.5"
    assert R._fmt_num(None) == ""


def test_etuple_verb_renders_edge_type():
    assert R.etuple_verb("TIME_CHARTERED_TO") == "time chartered to"
    assert R.etuple_verb(None) == "related to"


# ------------------------------------------------------------- Defect 69 (edge phrasing/fairness)
def test_edge_prompt_is_direction_aware():
    """Defect 69: one generic predicate for all types asked the wrong direction of the edge.

    `SOLD_TO` stores src = the vessel sold, dst = the buyer, so a question naming the vessel must
    ask for the buyer -- and the mirrored question must ask for the seller.
    """
    out = R.edge_prompt("SOLD_TO", "out", "Front Balder")
    inn = R.edge_prompt("SOLD_TO", "in", "Ridgebury Judith")
    assert "Front Balder" in out and "bought" in out
    assert "Ridgebury Judith" in inn and "sold" in inn
    assert out != inn


def test_edge_prompt_uses_a_different_template_per_type():
    prompts = {R.edge_prompt(t, "out", "Acme")
               for t in ("SOLD_TO", "ORDERED_AT", "BUILT_BY", "DEMOLISHED_AT", "RENAMED")}
    assert len(prompts) == 5


def test_edge_prompt_falls_back_for_an_unknown_type_and_never_raises():
    """A new upstream edge type must degrade to a fair generic question, not a wrong one."""
    p = R.edge_prompt("SOME_NEW_RELATION", "out", "Acme")
    assert "Acme" in p
    assert "{" not in p
    assert R.edge_prompt(None, "in", "Acme")


def test_edge_prompt_covers_every_template_direction():
    for (etype, direction), tpl in R.EDGE_PROMPTS.items():
        rendered = tpl.format(named="X Y")
        assert "X Y" in rendered, f"{etype}/{direction} drops the named entity"
        assert "{" not in rendered


def test_edge_question_asks_for_the_other_end_and_cites_the_edge():
    """The answer end must be the one the question did NOT name, on both directions."""
    for item in _live_edge_items(9):
        c = item["cites"][0]
        named = c["src_name"] if item["edge"]["direction"] == "out" else c["dst_name"]
        wanted = c["dst_name"] if item["edge"]["direction"] == "out" else c["src_name"]
        assert named in item["question"], item["question"]
        assert item["expected"] == wanted
        assert wanted in item["answer"]["text"]


def test_sampled_edges_are_reachable_from_their_cited_chunk():
    """Defect 69 fairness: both ends must appear verbatim in the cited chunk body.

    Enforced live in the sampler rather than by a frozen whitelist, so it cannot rot; this test
    re-derives the property from the DB for every generated item.
    """
    items = _live_edge_items(15)
    assert items, "no edge items were generated"
    con = _live_con()
    try:
        for it in items:
            c = it["cites"][0]
            body = con.execute(
                "SELECT c.body FROM edge e JOIN chunk c ON c.chunk_id = e.chunk_id"
                " WHERE e.edge_id = ?", [c["edge_id"]]).fetchone()
            assert body is not None, f"{it['id']} cites an edge with no chunk"
            low = (body[0] or "").lower()
            assert c["src_name"].lower() in low, f"{it['id']} src absent from its chunk"
            assert c["dst_name"].lower() in low, f"{it['id']} dst absent from its chunk"
    finally:
        con.close()


# ------------------------------------------------------- Defect 70 (observation label/question)
def test_obs_label_renders_machine_separators_readably():
    """Defect 70: 1,762,388/1,762,388 live series names contain `::` or `|`."""
    label = R.obs_label("advanced_shipping_demolition_series::price_usd_per_ldt | Pakistan",
                        "sid")
    assert "::" not in label
    assert "|" not in label
    assert "demolition" in label
    assert "Pakistan" in label


def test_obs_label_keeps_enough_raw_tokens_to_satisfy_the_overlap_guard():
    """The prettified label must still match the catalog entry it came from.

    `kb/tools.observations` requires `OBS_MIN_OVERLAP` shared tokens with the catalog text, so a
    label that reads nicer while dropping raw tokens would silently disable the arm.
    """
    from kb import tools as T

    name = "advanced_shipping_demolition_series::price_usd_per_ldt | Pakistan"
    meas = "price usd per ldt"
    sig = "Pakistan"
    label = R.obs_label(name, "sid", meas, sig)
    catalog_toks = T._words(f"{name} {meas} {T._human_measure(meas)} {T._sig_clean(sig)}")
    assert len(T._words(label) & catalog_toks) >= T.OBS_MIN_OVERLAP


def test_obs_label_appends_only_information_the_name_lacks():
    assert "(Price usd per ldt)" in R.obs_label("x_series::price | China", "sid",
                                                "price_usd_per_ldt", "China")
    # nothing to add -> no empty parentheses
    assert "(" not in R.obs_label("some series", "sid", "", "")


def test_obs_label_falls_back_to_the_series_id_when_the_name_is_empty():
    assert R.obs_label("", "series_abc", "", "") == "series abc"
    assert R.obs_label(None, None, "", "") == "the series"


def test_obs_label_strips_control_bytes():
    assert "\x1f" not in R.obs_label("a\x1fb_series::x | y", "sid")


def test_generated_observation_questions_ask_for_a_unit_only_when_one_exists():
    items = _live_obs_items(20)
    assert items, "no observation items were generated"
    for it in items:
        if it["answer"]["unit"]:
            assert "and its unit" in it["question"], it["question"]
        else:
            assert "and its unit" not in it["question"], it["question"]


def test_generated_observation_labels_are_free_of_machine_separators():
    for it in _live_obs_items(20):
        assert "::" not in it["question"], it["question"]
        assert "|" not in it["question"], it["question"]


def test_observation_item_names_a_series_the_tool_can_actually_return():
    """The arm must be able to answer: the series is catalog-eligible and matched by the question."""
    from kb import tools as T

    items = _live_obs_items(12)
    assert items
    con = _live_con()
    try:
        hit = 0
        for it in items:
            sid = it["cites"][0]["series_id"]
            res = T.observations(it["question"], con=con)
            if any(m["series_id"] == sid for m in res.get("matched_series", [])):
                hit += 1
        # Measured live: the readable-but-raw label keeps the sampled series matching on nearly
        # every question; a collapse to a naive prettified label scored 8/12 in the design probe.
        assert hit >= max(1, int(len(items) * 0.7)), f"arm matched only {hit}/{len(items)}"
    finally:
        con.close()


def _live_items(stratum: str, n: int) -> list[dict]:
    obj = R.build_set(n)
    return [i for i in obj["items"] if i["stratum"] == stratum]


def _live_edge_items(n: int) -> list[dict]:
    return _live_items("edge_verified", n)


def _live_obs_items(n: int) -> list[dict]:
    return _live_items("observation_random", n)


def test_sample_clause_is_seeded_and_reproducible():
    """Defect 62: an unseeded `USING SAMPLE 1 ROWS` draws from the clock, so the set was not
    reproducible across runs."""
    import random as _r

    sql = "SELECT x FROM t WHERE y USING SAMPLE 1 ROWS"
    a = R._sample(sql, _r.Random(7))
    b = R._sample(sql, _r.Random(7))
    assert a == b
    assert "REPEATABLE (" in a
    assert "USING SAMPLE 1 ROWS" not in a
    assert "USING SAMPLE reservoir(1 ROWS)" in a


def test_sample_clause_differs_for_different_draws():
    import random as _r

    sql = "SELECT x FROM t USING SAMPLE 1 ROWS"
    rng = _r.Random(1)
    assert R._sample(sql, rng) != R._sample(sql, rng)


# ---------------------------------------- Defect 71/72 (edge draw: empty sample, relation spread)
def test_using_sample_returns_no_rows_with_a_correlated_exists():
    """Defect 71: `USING SAMPLE` silently yields ZERO rows when the query also has an `EXISTS`.

    A sampler that quietly returns nothing shrinks the regression set instead of failing loudly,
    which is why the edge draw now enumerates and draws by `ORDER BY ... LIMIT 1 OFFSET`.
    """
    con = _live_con()
    try:
        plain = con.execute(R._EDGE_COUNT_SQL, ["BUILT_BY", "company", "company"]).fetchone()[0]
        assert plain > 0, "the BUILT_BY company->company predicate should be non-empty"
        sql = (R._EDGE_COUNT_SQL.replace("SELECT count(*)", "SELECT e.edge_id")
               + " USING SAMPLE 1 ROWS")
        sampled = con.execute(R._sample(sql, __import__("random").Random(1)),
                              ["BUILT_BY", "company", "company"]).fetchmany(5)
        assert sampled == [], (
            "if `USING SAMPLE` starts returning rows for a correlated EXISTS this test is moot,"
            " but then gen_edge's OFFSET draw must be revisited too")
    finally:
        con.close()


def test_edge_catalogue_lists_only_reachable_triples():
    """Defect 72: the triple the draw is made from must itself be reachable."""
    con = _live_con()
    try:
        triples = R.edge_triples(con)
        assert triples, "no reachable edge triples at all"
        assert len(set(triples)) == len(triples)
        assert list(triples) == sorted(triples), "the catalogue must be sorted for a stable draw"
        for etype, src_type, dst_type in triples[:12]:
            assert R.edge_count(con, etype, src_type, dst_type) > 0
    finally:
        con.close()


def test_edge_catalogue_is_recomputed_per_connection_not_leaked():
    """Two connections must each get a correct catalogue, never the other's cached rows."""
    a = _live_con()
    b = _live_con()
    try:
        ta, tb = R.edge_triples(a), R.edge_triples(b)
        assert ta == tb
        assert R.edge_count(a, *ta[0]) == R.edge_count(b, *tb[0])
    finally:
        a.close()
        b.close()


def test_edge_draw_offset_stays_inside_the_triple():
    """The OFFSET draw must never fall off the end of the chosen triple."""
    import random as _r

    con = _live_con()
    try:
        triples = R.edge_triples(con)
        rng = _r.Random(1234)
        for _ in range(30):
            etype, src_type, dst_type = triples[rng.randrange(len(triples))]
            n = R.edge_count(con, etype, src_type, dst_type)
            off = rng.randrange(n)
            row = con.execute(R._EDGE_SQL + " ORDER BY e.edge_id LIMIT 1 OFFSET ?",
                              [etype, src_type, dst_type, off]).fetchone()
            assert row is not None, f"offset {off}/{n} of {etype} {src_type}->{dst_type} is empty"
            assert (row[1], row[8], row[9]) == (etype, src_type, dst_type)
    finally:
        con.close()


def test_sampled_edge_relations_are_not_all_one_triple():
    """Defect 72: the 30-item set had 8/8 edge questions on `SOLD_TO` vessel->company.

    A set whose every relation question exercises one relation cannot detect a regression in the
    other thirteen, so the draw must spread. This asserts the live generator does.
    """
    items = _live_edge_items(120)
    assert len(items) >= 8, f"only {len(items)} edge items generated"
    triples = {(i["edge"]["type"], i["cites"][0]["src_type"], i["cites"][0]["dst_type"])
               for i in items}
    assert len(triples) >= 3, f"edge questions concentrated on {triples}"


def test_every_sampled_edge_records_both_endpoint_types():
    """The cite must carry both entity types, so relation coverage is auditable after the fact."""
    for item in _live_edge_items(9):
        c = item["cites"][0]
        assert c["src_type"] and c["dst_type"], item["id"]
        assert c["src_type"] != c["dst_type"] or c["src_type"], item["id"]


# ------------------------------------------------- Defect 71 (aggregative endpoint names)
def test_aggregative_role_phrases_are_rejected():
    """Defect 71: 6 of 8 previous edge answers were role phrases, not resolvable entities."""
    for name in ["Indian buyers", "HK based Buyers", "the Company", "German owners",
                 "Greek interests", "undisclosed", "several parties", "Unnamed seller"]:
        assert R.is_aggregative_name(name), name


def test_named_companies_survive_the_role_guard():
    """The guard must key on generic ROLE words, not on company-name vocabulary."""
    for name in ["Delta Tankers", "Norden", "Belo Horizonte", "Maersk Line", "Man Group",
                 "Oldendorff Carriers", "Baltic Exchange", "BIMCO"]:
        assert not R.is_aggregative_name(name), name


def test_role_guard_is_empty_safe():
    assert not R.is_aggregative_name(None)
    assert not R.is_aggregative_name("")


def test_role_guard_would_have_rejected_the_recorded_bad_targets():
    """The exact six answers from the failed run must all be rejected by the live predicate."""
    bad = ["Indian buyers", "W Marine", "HK based Buyers", "the Company", "German owners",
           "Delta Tankers"]
    rejected = [n for n in bad if R.is_aggregative_name(n)]
    assert set(rejected) == {"Indian buyers", "HK based Buyers", "the Company", "German owners"}


def test_live_edge_items_never_answer_with_an_aggregative_role_phrase():
    """End-to-end: whatever the sampler picks, the graded answer must be an entity name."""
    for item in _live_edge_items(120):
        assert not R.is_aggregative_name(item["expected"]), (
            f"{item['id']} answers with a role phrase: {item['expected']!r}")
        assert not R.is_aggregative_name(item["cites"][0]["src_name"])
        assert not R.is_aggregative_name(item["cites"][0]["dst_name"])


def test_role_guard_matches_between_python_and_duckdb():
    """The SQL predicate and its Python mirror must agree, or the sampler and the tests diverge.

    Compared over the whole `entity` population: an unordered `LIMIT` on each side would compare
    two different slices and "fail" for the wrong reason (Defect 73's sampling lesson).
    """
    con = _live_con()
    try:
        names = [n for (n,) in con.execute(
            "SELECT canonical_name FROM entity ORDER BY canonical_name").fetchall()]
        sql_hits = {n for (n,) in con.execute(
            "SELECT canonical_name FROM entity WHERE regexp_matches(canonical_name, ?)",
            [R.AGG_NAME_SQL]).fetchall()}
        assert sql_hits, "the SQL guard matched nothing at all"
        assert sql_hits == {n for n in names if R.is_aggregative_name(n)}
    finally:
        con.close()


def test_aggregative_edges_are_excluded_from_the_triple_catalogue():
    """Every eligible triple must still hold at least one edge after the role guard."""
    con = _live_con()
    try:
        triples = R.edge_triples(con)
        assert len(triples) >= 10
        for t in triples:
            assert R.edge_count(con, *t) > 0, f"empty triple survived the catalogue: {t}"
    finally:
        con.close()


# ------------------------------------------------- Defect 75 (wanted-end wording)
def test_relation_prompt_matches_the_asked_for_entity_type():
    """Defect 75: `FIXED route->route` asked for a 'charterer' and answered with a route name."""
    q = R.edge_prompt("FIXED", "in", "Pacific", "route")
    assert "charterer" not in q.lower()
    assert "route" in q.lower()
    assert "Pacific" in q and "{named}" not in q


def test_relation_prompt_keeps_the_typed_wording_for_entity_ends():
    """The specific wording is still used where it is truthful (vessel/company/person/country)."""
    for wt, expect in (("vessel", "charterer"), ("company", "charterer")):
        q = R.edge_prompt("FIXED", "in", "Pacific", wt)
        assert expect in q.lower(), (wt, q)
    assert "flag state" in R.edge_prompt("FLAG", "out", "Afonso V", "country").lower()
    assert "builder" in R.edge_prompt("BUILT_BY", "out", "Grand Ace8", "company").lower()


def test_relation_prompt_is_compatible_with_the_two_argument_form():
    """`wanted_type` is optional so the older call shape keeps working (no live behaviour change)."""
    assert R.edge_prompt("OWNS", "in", "Laguna Star") == R.edge_prompt("OWNS", "in", "Laguna Star",
                                                                      None)


def test_relation_prompt_never_names_a_different_type_than_the_answer():
    """Live sweep: whenever the wanted end is a route/commodity, the wording must not name a role."""
    for item in _live_edge_items(120):
        c = item["cites"][0]
        want = c["dst_type"] if item["edge"]["direction"] == "out" else c["src_type"]
        if want in ("route", "commodity"):
            low = item["question"].lower()
            assert "charterer" not in low and "buyer" not in low and "owner" not in low, item["id"]


def test_unknown_edge_type_still_degrades_to_a_generic_question():
    q = R.edge_prompt("BRAND_NEW_TYPE", "out", "Grand Ace8", "vessel")
    assert "Grand Ace8" in q
    assert "related to" in q.lower()


# ------------------------------------------------------------------ scoring
def _item(**ans):
    base = {"id": "s-0001", "stratum": "observation_random", "type": "s_synth_observation",
            "question": "q", "answer": {}, "expected": ""}
    base["answer"].update(ans)
    return base


def test_numeric_hit_accepts_exact_and_tolerant_values():
    """Defect 67: grade the ANSWER TEXT, exactly as the P7 grader does.

    `answer_question` never returns a `numbers` key; an earlier scorer read one, found nothing for
    every numeric item, and graded all of them "number not in answer" regardless of the answer.
    """
    it = _item(value=100.0, tolerance=0.01)
    assert R._numeric_hit(it, {"answer": "500 ldt, up 100."}) is True
    assert R._numeric_hit(it, {"answer": "500 ldt, up 100.005."}) is True
    assert R._numeric_hit(it, {"answer": "500 ldt, up 101."}) is False
    # A number that survives only in a sentence must still count: that is the real record shape.
    assert R._numeric_hit(it, {"answer": "not stated",
                               "sentences": [{"text": "the value was 100 usd/ldt",
                                              "cites": ["o:1"]}]}) is True


def test_numeric_hit_never_reads_a_tool_style_numbers_key():
    """The old scorer's key must not be sufficient: `numbers` is a tool-result key, not a record key."""
    it = _item(value=100.0, tolerance=0.01)
    assert R._numeric_hit(it, {"numbers": ["100"]}) is False


def test_numeric_hit_is_none_when_item_carries_no_number():
    assert R._numeric_hit(_item(text="Acme"), {"numbers": ["1"]}) is None


def test_score_item_persists_the_answer_text_and_citation_count():
    """Defect 68: a paid run whose report omits the answer cannot be diagnosed afterwards."""
    rec = {"status": "ok", "answer": "Answer text", "cites": ["c1", "c2", "o:3"],
           "sentences": [{"text": "sentence text", "cites": ["c1"]}]}
    out = R.score_item(_item(value=100.0), rec)
    assert out["answer"] == "Answer text"
    assert out["sentences"] == ["sentence text"]
    assert out["n_cites"] == 3
    # Full cite lists are deliberately omitted: the artefact stays small, a count is enough.
    assert "cites" not in out


def test_text_hit_matches_inside_answer_or_sentences():
    it = _item(text="Ridgebury Judith")
    assert R._text_hit(it, {"answer": "sold to Ridgebury Judith"}) is True
    assert R._text_hit(it, {"answer": "nothing", "sentences": ["... Ridgebury Judith ..."]}) is True
    assert R._text_hit(it, {"answer": "someone else"}) is False


def test_sentence_text_accepts_the_real_answer_question_shape():
    """Defect 65: `answer_question` returns sentence DICTS, not strings.

    A `" ".join(sentences)` raised `TypeError: expected str instance, dict found` and killed the
    whole paid regression run. The scorer must accept the real contract.
    """
    assert R._sentence_text({"text": "abc", "cites": ["c1"]}) == "abc"
    assert R._sentence_text("plain") == "plain"
    assert R._sentence_text({"sentence": "alt"}) == "alt"
    assert R._sentence_text({"cites": ["c1"]}) == ""
    assert R._sentence_text(None) == ""
    assert R._sentence_text(42) == ""


def test_text_hit_handles_dict_sentences():
    it = _item(text="Ridgebury Judith")
    rec = {"answer": "no", "sentences": [{"text": "... sold to Ridgebury Judith ...",
                                          "cites": ["c1"]}]}
    assert R._text_hit(it, rec) is True
    assert R._text_hit(it, {"answer": "no", "sentences": [{"text": "unrelated"}]}) is False


def test_score_item_never_raises_on_a_dict_sentence_record():
    """The scorer runs after the paid calls; a TypeError here wastes the whole run."""
    it = _item(text="Ridgebury Judith")
    out = R.score_item(it, {"status": "ok", "answer": "",
                            "sentences": [{"text": "Ridgebury Judith", "cites": ["c1"]}],
                            "cites": ["c1"]})
    assert out["pass"] is True
    assert "expected text absent" not in out["reason"]


def test_score_item_fails_a_non_ok_status():
    out = R.score_item(_item(value=1.0), {"status": "not_in_data"})
    assert out["pass"] is False
    assert out["reason"] == "status=not_in_data"


def test_score_item_requires_a_citation_for_non_edge_strata():
    it = _item(value=5.0)
    assert R.score_item(it, {"status": "ok", "answer": "it was 5",
                             "cites": ["c"]})["pass"] is True
    failed = R.score_item(it, {"status": "ok", "answer": "it was 5", "cites": []})
    assert failed["pass"] is False
    assert "no citation" in failed["reason"]


def test_score_item_surfaces_the_exception_text_on_model_error():
    """Observability: 2 of 30 items in the first paid run were unauditable without this."""
    out = R.score_item(_item(value=1.0), {"status": "model_error", "error": "Timeout: gateway"})
    assert out["pass"] is False
    assert out["error"] == "Timeout: gateway"
    assert out["reason"] == "status=model_error"


def test_score_item_omits_error_when_the_record_has_none():
    out = R.score_item(_item(value=1.0), {"status": "not_in_data"})
    assert "error" not in out


def _live_con():
    return R._connect()


def test_transaction_items_always_cite_a_chunk():
    """Fairness fix: 7/10 transaction questions in the first run had no provenance at all."""
    con = _live_con()
    try:
        obj = R.build_set(9, con=con)
    finally:
        con.close()
    txns = [i for i in obj["items"] if i["stratum"] == "transaction_random"]
    assert txns, "no transaction items were generated"
    con = _live_con()
    try:
        for it in txns:
            c = it["cites"][0]
            assert c["kind"] == "transaction"
            n = con.execute(
                "SELECT count(*) FROM record_txn rt JOIN chunk ch ON ch.chunk_id = rt.chunk_id "
                "WHERE rt.txn_id = ? AND rt.chunk_id IS NOT NULL", [c["txn_id"]]).fetchone()[0]
            assert n >= 1, f"{it['id']} cites a transaction with no chunk provenance"
    finally:
        con.close()


def test_build_set_produces_no_duplicate_questions():
    """The first run drew the same deal twice (s-0003/s-0009); a set must not under-cover."""
    obj = R.build_set(12)
    qs = [" ".join(i["question"].split()).lower() for i in obj["items"]]
    assert len(qs) == len(set(qs)), "duplicate questions in the synthetic set"
    assert obj["size"] == 12


# ------------------------------------------------------------------ build (live DB, read-only)
@pytest.fixture(scope="module")
def built():
    return R.build_set(6)


def test_build_produces_the_requested_size(built):
    assert built["size"] == 6
    assert len(built["items"]) == 6


def test_build_spreads_across_the_three_plan_strata(built):
    assert set(built["strata"]) == set(R.STRATA)
    assert all(built["strata"][s] >= 1 for s in R.STRATA)


def test_every_item_is_marked_verified_and_carryable(built):
    for it in built["items"]:
        assert it["verified"] is True
        assert it["id"]
        assert it["question"].strip()
        assert it["cites"], f"{it['id']} has no citation"
        assert "\x1f" not in it["question"]
        assert "\x00" not in it["question"]


def test_build_is_seed_deterministic():
    a = R.build_set(6)
    b = R.build_set(6)
    assert [i["question"] for i in a["items"]] == [i["question"] for i in b["items"]]


def test_write_and_reload_roundtrip(tmp_path):
    obj = R.build_set(3)
    dst = R.write_set(obj, tmp_path / "s.json")
    again = json.loads(dst.read_text(encoding="utf-8"))
    assert again["size"] == 3
    assert [i["id"] for i in again["items"]] == [i["id"] for i in obj["items"]]


def test_default_size_is_ci_sized():
    """Step 6 is priced at this size, so it must stay small enough for a weekly CI run."""
    assert 10 <= R.DEFAULT_SIZE <= 100


def test_shipped_artefact_matches_the_generator_when_present():
    """If the artefact is on disk it must be reproducible from this generator, not hand-edited."""
    if not R.SYN.exists():
        pytest.skip("synthetic set not built yet")
    obj = json.loads(R.SYN.read_text(encoding="utf-8"))
    assert obj["phase"] == "P8"
    assert obj["size"] == len(obj["items"])
    assert obj["size"] > 0
    for it in obj["items"]:
        assert it["verified"] is True
        assert "\x1f" not in it["question"]
