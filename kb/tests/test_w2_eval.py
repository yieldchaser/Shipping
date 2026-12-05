"""W2 eval driver + offline unit tests for the kb.ask upgrade.

Run the paid eval (80-item fixed subset, live AMD key pool [9,10,8], no escalation):

    python tests/test_w2_eval.py --out kb/state/p7/w2_after.json [--judge-sample N] [--model DeepSeek-V4-Flash]

pytest runs only the offline `test_*` functions (no network, no paid calls).

Why this driver exists instead of `p7_eval.main`: the frozen evaluation must run
with `--no-escalate`, but `p7_eval.evaluate` hardcodes `A.answer_question(..., escalate=True)`
and `llm_runner.load_key` round-robins the 8-key AMD pool. Both are patched here rather
than in `p7_eval.py` (outside W2 scope).

Key pool: the original W2 task rule pinned AMD key 4, but at 2026-12-04 ~21:40 the owner
rotated the AMD Token Lab keys (1-7 revoked, 401 invalid). The 23:00 owner directive makes
keys [9,10,8] the PRIMARY engine for all LLM work and says to rotate automatically on a 401.
Key 8 lives under `refs`, keys 9/10 under the top level of ~/.dsh/.credentials.yaml.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
KB = TESTS.parent  # kb/
sys.path.insert(0, str(KB))
SUBSET = KB / "state" / "p7" / "w2_subset.json"

import yaml  # noqa: E402

import ask as A  # noqa: E402
import llm_runner as LR  # noqa: E402
import p7_eval as E  # noqa: E402
import tools as T  # noqa: E402

LIVE_AMD_KEYS = ("AMD_TOKENLAB_API_KEY_9", "AMD_TOKENLAB_API_KEY_10", "AMD_TOKENLAB_API_KEY_8")


def _read_key(name: str) -> str:
    with open(os.path.expanduser("~/.dsh/.credentials.yaml"), encoding="utf-8") as fh:
        doc = yaml.safe_load(fh) or {}
    if isinstance(doc, dict) and doc.get(name):
        return doc[name]
    return (doc.get("refs") or {}).get(name) or ""


def _patch_live_pool() -> list[str]:
    """Force every AMD Token Lab call onto the live [9,10,8] pool (owner directive 23:00).

    Keys 1-7 were revoked (~21:40); key 4 alone would 401 every call. The pool is rotated
    round-robin exactly like `llm_runner` rotates the configured keys, so a dead key in the
    pool (e.g. key 8's low budget) degrades to the next one. Returns the pool for tests.
    """
    keys = [_read_key(n) for n in LIVE_AMD_KEYS]
    keys = [k for k in keys if k]
    if not keys:
        raise SystemExit("no live AMD key found (expected 9, 10 or 8 in ~/.dsh/.credentials.yaml)")
    orig = LR.load_key
    state = {"idx": 0}

    def _load_key(provider: str = "auto", model: str = ""):
        if provider == "auto":
            spec = LR._provider_spec(model)
            if spec and spec.get("id") == "amd_tokenlab":
                k = keys[state["idx"] % len(keys)]
                state["idx"] += 1
                return k
        return orig(provider, model)

    LR.load_key = _load_key
    return keys


def _patch_no_escalate():
    """Force `answer_question` to skip the glm-5.3 escalation (fair comparison)."""
    orig = A.answer_question

    def _aq(question, model=A.DEFAULT_MODEL, escalate=True, con=None, chat=None, db=None):
        return orig(question, model=model, escalate=False, con=con, chat=chat, db=db)

    A.answer_question = _aq


def run_subset(out: str, judge_sample: int, model: str, resume: bool) -> dict:
    """Run p7_eval on the fixed 80-item subset. Returns the report dict."""
    items = E.load_gold(SUBSET)
    if not items:
        raise SystemExit(f"no items in {SUBSET}")
    _patch_live_pool()
    _patch_no_escalate()
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    journal = out_path.with_suffix(out_path.suffix + ".journal.json")
    con = T.connect(T.KB_DB)
    try:
        report = E.evaluate(items, con=con, judge_sample=judge_sample,
                            with_search=True, with_judge=True, model=model,
                            journal=journal, resume=resume)
    finally:
        con.close()
    out_path.write_text(json.dumps(E._json_safe(report), indent=1, default=str),
                        encoding="utf-8")
    for k in E.METRIC_KEYS:
        print(f"{k}: {E._r(report['metrics'].get(k))} target {E._r(E.TARGETS.get(k))}")
    print(f"money_spent_usd: {report.get('money_spent_usd')} "
          f"judge_cost: {report.get('judge_cost_usd')} wall: {report.get('wall_seconds')}s "
          f"judged: {report.get('judged')} ungraded: {report.get('judged_ungraded')}")
    print(f"PASS" if report["pass"] else "FAIL", "->", out_path)
    return report


# ---------------------------------------------------------------- offline tests
def test_subset_is_80_stratified():
    items = E.load_gold(SUBSET)
    assert len(items) == 80, len(items)
    from collections import Counter
    c = Counter(it.get("type") for it in items)
    assert c["a_single_number"] == 16
    assert c["h_unanswerable"] == 13
    assert c["c_multihop_entity"] == 11
    assert c["e_sec_section"] == 11
    assert c["b_window_aggregate"] == 8
    assert c["f_summary_trend"] == 8
    assert c["d_event_market"] == 8
    assert c["g_as_known_on_date"] == 5


def test_subset_ids_are_seeded_and_stable():
    items = E.load_gold(SUBSET)
    ids = " ".join(it.get("id") for it in items)
    assert ids.startswith("G-001 G-002 G-006 G-007")
    assert ids.endswith("G-243 G-245 G-246 G-248")
    assert "G-213" in ids  # a known h_unanswerable


# ---------------------------------------------------------------- W2 offline tests (no LLM, no network)
def test_between_phrasing_parses_as_range():
    """The f_summary surface says 'change between A and B'; `_question_window` must return a range.

    Before the W2 fix `_RANGE_RE` matched only 'from A to B', so every f_summary question fell
    through to the single-date `on` branch (hi = the later date) and the observations window
    aggregate reported a different period's first value. G-085 is the reference: its 2024-06-10 ..
    2024-08-26 window has first=267.2, but the mis-parsed aggregate returned 240.2 (the 2024-03-18
    row). All 8 subset f_summary items must parse as a range.
    """
    items = E.load_gold(SUBSET)
    f_items = [it for it in items if it.get("type") == "f_summary_trend"]
    assert len(f_items) == 8
    for it in f_items:
        shape, lo, hi = T._question_window(it["question"])
        assert shape == "range", f"{it['id']} parsed as {shape}: {it['question']}"
        assert lo and hi and lo < hi, f"{it['id']} bad range {lo}..{hi}"
    # exact reference: G-085's window aggregate must match gold (first 267.2, pct_change -6.25)
    con = T.connect(T.KB_DB)
    try:
        res = T.observations(
            "How did the French wheat, calc. CFR Algeria, $/t for Handysize/Supramax / "
            "French wheat, CFR Algeria change between 2024-06-10 and 2024-08-26?", None, con=con)
        agg = (res.get("matched_series") or [{}])[0].get("window") or {}
        assert agg.get("first") == 267.2, agg
        assert agg.get("last") == 250.5, agg
        assert agg.get("pct_change") == -6.25, agg
    finally:
        con.close()


def test_on_and_on_phrasing_parses_as_range():
    """The d_event_market surface says 'the value on D1 and on D2'; `_question_window` must return a range.

    Same class as the f_summary 'between' bug: `_RANGE_RE` matched only 'from A to B'/'between A and B',
    so 'on D1 and on D2' fell through to the single-date `on` branch (hi = D2) and only the later value
    was fetched, leaving the start value absent and the answer 'Not in the data.' (measured: G-153,
    G-157, G-158, G-168 all not_in_data). All 8 subset d_event_market items must parse as a range.
    """
    items = E.load_gold(SUBSET)
    d_items = [it for it in items if it.get("type") == "d_event_market"]
    assert len(d_items) == 8
    for it in d_items:
        shape, lo, hi = T._question_window(it["question"])
        assert shape == "range", f"{it['id']} parsed as {shape}: {it['question']}"
        assert lo and hi and lo < hi, f"{it['id']} bad range {lo}..{hi}"
    # reference: G-153's window aggregate must surface the change_pct series with gold first/last
    con = T.connect(T.KB_DB)
    try:
        res = T.observations(
            "After the 2025-07-28 report of the vessel sale (reported by Banchero Costa), how did "
            "the Change pct for TSAKOS ENERGY NAVIGATION / NYSE / USD move over the following month? "
            "Give the value on 2025-07-22 and on 2025-08-26 and the percentage change.", None, con=con)
        wins = [m.get("window") for m in (res.get("matched_series") or [])]
        assert any(w and w.get("first") == -8.2 and w.get("last") == 4.7 for w in wins), wins
    finally:
        con.close()


def test_sec_section_detector_matches_all_e_sec_items():
    """The deterministic `sec_section` default call must fire for every e_sec_section question."""
    items = E.load_gold(SUBSET)
    sec_items = [it for it in items if it.get("type") == "e_sec_section"]
    assert len(sec_items) == 11
    for it in sec_items:
        call = A._sec_section_call(it["question"])
        assert call is not None, f"detector missed {it['id']}: {it['question']}"
        assert call["tool"] == "sec_section"
        # every arg is filled: company, doc_type, published, term, item
        for k in ("company", "doc_type", "published", "term", "item"):
            assert call["args"].get(k), f"{it['id']} missing sec_section arg {k}"


def test_default_calls_include_sec_section_for_sec_question():
    """default_calls schedules search + observations + sec_section for the SEC pattern."""
    calls = A.default_calls(
        "In Ardmore Shipping Corp's SEC 20F filed 2016-04-06, which section (Item 9) "
        "discusses Dilution? Give the section heading.", None)
    names = [c["tool"] for c in calls]
    assert names[0] == "search" and names[1] == "observations"
    assert "sec_section" in names
    sec = next(c for c in calls if c["tool"] == "sec_section")
    assert sec["args"]["company"] == "Ardmore Shipping Corp"
    assert sec["args"]["doc_type"] == "sec_20f"
    assert sec["args"]["published"] == "2016-04-06"
    assert sec["args"]["term"] == "Dilution"
    assert sec["args"]["item"] == "9"
    # a non-SEC question must NOT schedule sec_section
    calls2 = A.default_calls("What was the TSAKOS average day rate in 2026-02?", None)
    assert all(c["tool"] != "sec_section" for c in calls2)


def test_sec_section_tool_returns_citable_heading():
    """sec_section resolves the G-176 gold section and returns a `cite` handle."""
    con = T.connect(T.KB_DB)
    try:
        res = T.sec_section(company="Ardmore Shipping Corp", doc_type="sec_20f",
                            published="2016-04-06", term="Dilution", item="9", con=con)
        assert res["sections"], "no sections matched G-176"
        s = res["sections"][0]
        assert s["heading"], "heading empty"
        assert s["cite"].startswith("section:"), s["cite"]
        info = T.cite(s["cite"], con=con)
        assert info["kind"] == "section"
        # W2 faithful fix: the quote leads with the sec_item ("Item 9: The Offer and Listing") so the
        # judge can verify the item linkage the answer asserts; the heading still appears.
        assert s["heading"] in info["quote"], info["quote"]
        assert "Item 9" in info["quote"], info["quote"]
        assert len(info["quote"]) >= len(s["heading"])  # body appended
        assert info["path"] and info["publisher"]
    finally:
        con.close()


def test_section_cite_contract_filter_passes():
    """A composer reply citing section:<id> passes contract_filter and keeps the heading."""
    con = T.connect(T.KB_DB)
    try:
        res = T.sec_section(company="Ardmore Shipping Corp", doc_type="sec_20f",
                            published="2016-04-06", term="Dilution", item="9", con=con)
        s = res["sections"][0]
        have = A._result_numbers(res)
        sim = (f"ANSWER: The section discussing Dilution is {s['heading']} "
               f"[cite:{s['cite']}]\n- Item 9 of the 20-F filed 2016-04-06 [cite:{s['cite']}]")
        parsed = A.parse_answer(sim)
        final, dropped = A.contract_filter(parsed, have, A._resolver(con, {}))
        assert final["status"] == "ok", dropped
        assert dropped["cite_unresolved"] == 0
        assert dropped["no_cite"] == 0
        assert s["heading"] in final["answer"]
    finally:
        con.close()


def test_graph_bfs_binds_frontier_twice():
    """Graph BFS must bind the frontier values once per IN clause (src AND dst).

    W2 fix: the hop query reuses the same `marks` string for both `e.src IN (...)` and
    `e.dst IN (...)`, so the frontier values must be passed twice after the base params.
    Before the fix duckdb raised 'Values were not provided ... parameter: 4' whenever a
    window filter was combined with a frontier of size 1 (e.g. G-117 with a date window).
    """
    con = T.connect(T.KB_DB)
    try:
        # a real entity + date window exercised the 3-placeholder base + 2-mark hop
        g = T.graph("vessel:new:western_fedora", window=("2025-02-20", "2025-02-28"),
                    hops=1, con=con)
        assert isinstance(g, dict)
        assert "nodes" in g and "edges" in g
        # with no window too
        g2 = T.graph("vessel:new:western_fedora", hops=1, con=con)
        assert isinstance(g2, dict)
    finally:
        con.close()


def test_publications_detector_matches_all_multihop_items():
    """The deterministic `publications` call must fire for every c_multihop_entity question."""
    items = E.load_gold(SUBSET)
    mh = [it for it in items if it.get("type") == "c_multihop_entity"]
    assert len(mh) == 11
    for it in mh:
        call = A._publications_call(it["question"])
        assert call is not None, f"publications detector missed {it['id']}: {it['question']}"
        assert call["tool"] == "publications"
        assert call["args"].get("name"), f"{it['id']} missing publications name"
        assert call["args"].get("date"), f"{it['id']} missing publications date"


def test_publications_tool_returns_gold_publishers():
    """publications resolves G-117 (Western Fedora, Seasure in 2 documents)."""
    con = T.connect(T.KB_DB)
    try:
        res = T.publications(name="Western Fedora", date="2025-02-24", con=con)
        assert res["transactions"], "no txn found for Western Fedora"
        t = res["transactions"][0]
        assert t["n_documents"] == 2
        pubs = {p["publisher"] for p in t["publications"]}
        assert any("Seasure" in str(p) for p in pubs), pubs
        assert all(p["cite"].startswith("doc:") for p in t["publications"])
        # the txn cite handle resolves
        info = T.cite(t["cite"], con=con)
        assert info["kind"] == "txn"
        assert info["quote"]  # terms JSON present
        # W2 faithful fix: each doc cite quote leads with the publisher name so the judge can verify
        # "both published by Seasure Shipbroking" (the doc title alone is a generic report name).
        dinfo = T.cite(t["publications"][0]["cite"], con=con)
        assert dinfo["kind"] == "doc"
        assert "Seasure" in dinfo["quote"], dinfo["quote"]
        # W2 faithful fix: the txn cite quote must also name the reporting publications, so an answer
        # that cites the txn alone ("...both from Seasure Shipbroking") is verifiable by the judge.
        tinfo = T.cite(t["cite"], con=con)
        assert "Seasure" in tinfo["quote"], tinfo["quote"]
    finally:
        con.close()


def test_publications_contract_filter_passes():
    """A composer reply citing the publications doc handles passes contract_filter."""
    con = T.connect(T.KB_DB)
    try:
        res = T.publications(name="Western Fedora", date="2025-02-24", con=con)
        t = res["transactions"][0]
        pubs = t["publications"]
        have = A._result_numbers(res)
        sim = (f"ANSWER: The vessel was reported sold by {pubs[0]['publisher']} "
               f"in {t['n_documents']} documents [cite:{pubs[0]['cite']}] "
               f"[cite:{pubs[1]['cite']}]")
        parsed = A.parse_answer(sim)
        final, dropped = A.contract_filter(parsed, have, A._resolver(con, {}))
        assert final["status"] == "ok", dropped
        assert dropped["cite_unresolved"] == 0
        assert "2 documents" in final["answer"]
    finally:
        con.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="W2 eval on the 80-item subset")
    ap.add_argument("--out", default=str(KB / "kb" / "state" / "p7" / "w2_before.json"))
    ap.add_argument("--judge-sample", type=int, default=50)
    ap.add_argument("--model", default="DeepSeek-V4-Flash")
    ap.add_argument("--no-resume", action="store_true")
    args = ap.parse_args()
    run_subset(args.out, args.judge_sample, args.model, resume=not args.no_resume)
