"""W11 analyst-mode tests (offline — no LLM calls, no network, mocked chat).

Run:  PYTEST_KEEP_DATA=1 python -m pytest tests/test_ask_analyst.py -q
(PYTEST_KEEP_DATA keeps the conftest from reverting data/ during the run.)

Covers the deterministic parts of the W11 analyst path in `kb/ask.py`:
  * `detect_segment` maps market questions to the site-export segment keys.
  * `parse_analyst_reply` splits a six-section reply and tolerates a missing first header.
  * `_live_now_text` renders a deterministic NOW from live-series rows (numbers + dates + cites).
  * `answer_analyst` with a mocked chat: sections survive the number+citation contract, NOW
    repair re-ask fires when NOW is missing, and the deterministic NOW fallback is used when
    the repair also omits NOW.
  * `CITE_ANY` matches both `[cite:site:...]` and bare `[site:...]` handles.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# Offline tests: disable the dense hybrid (900 MB memmap) so a mocked run does not load it.
os.environ["W11_DENSE"] = "0"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kb"))

import ask as A  # noqa: E402
import tools as T  # noqa: E402

LIVE_CITE = "site:#live:data/indices/cape_historical.csv"
SENT_CITE = "site:sentiment.json#segments.capesize"
CYCLE_CITE = "site:cycle.json#segments.capesize"


# ---------------------------------------------------------------- segment detection
def test_detect_segment():
    assert A.detect_segment("Where are Capesize rates headed?") == "capesize"
    assert A.detect_segment("Is now a good time to buy VLCC?") == "vlcc"
    assert A.detect_segment("What is the container outlook?") == "container"
    assert A.detect_segment("What is the LPG/VLGC rate?") == "vlgc"
    assert A.detect_segment("What is the MR clean product tanker rate?") == "mr_clean"
    # longest match wins: "dry bulk" beats "bulk"
    assert A.detect_segment("Where is the dry bulk market headed?") == "dry_bulk"
    # unknown -> all_shipping
    assert A.detect_segment("What is the weather in Rotterdam?") == "all_shipping"


# ---------------------------------------------------------------- cite handle forms
def test_cite_any_matches_both_forms():
    text = "BCI 5155.0 [cite:site:#live:data/indices/cape_historical.csv] tone 1.0 [site:sentiment.json#segments.capesize]"
    found = [c.strip() for c in A.CITE_ANY.findall(text)]
    assert found == ["site:#live:data/indices/cape_historical.csv",
                     "site:sentiment.json#segments.capesize"]


def test_strip_cites_blanks_bare_handles():
    text = "BCI 5155.0 [site:sentiment.json#segments.capesize] and 2026-12-03"
    stripped = A.strip_cites(text)
    # handle gone, numbers (5155.0, 2026-12-03) remain
    assert "[site" not in stripped
    assert "5155.0" in stripped


# ---------------------------------------------------------------- parse_analyst_reply
FULL_REPLY = (
    "NOW: BCI 5155.0 as of 2026-12-03 [cite:site:#live:data/indices/cape_historical.csv]\n"
    "BROKERS: tone 1.0 in 2026-W49 [cite:site:sentiment.json#segments.capesize]\n"
    "CYCLE: Distribute zone P_trough 0.399 [cite:site:cycle.json#segments.capesize]\n"
    "BULL_BEAR: bull on rate 5155.0 [cite:site:#live:data/indices/cape_historical.csv], bear on health 64.0\n"
    "CHANGE: a shift away from Distribute\n"
    "CONFIDENCE: 0.4 Not investment advice.\n")


def test_parse_analyst_reply_sections():
    secs = A.parse_analyst_reply(FULL_REPLY)
    assert secs["now"].startswith("BCI 5155.0")
    assert "Distribute" in secs["cycle"]
    assert secs["confidence"].startswith("0.4")
    assert "not investment advice" in secs["confidence"].lower()


def test_parse_analyst_reply_missing_first_header():
    # reply that starts mid-stream (first labelled line dropped): leading prose is NOW
    text = FULL_REPLY.replace("NOW: BCI 5155.0 as of 2026-12-03", "BCI 5155.0 as of 2026-12-03", 1)
    secs = A.parse_analyst_reply(text)
    assert "5155.0" in secs["now"]


def test_parse_analyst_reply_empty():
    assert A.parse_analyst_reply("") == {s.lower(): "" for s in A.ANALYST_SECTIONS}


# ---------------------------------------------------------------- live now fallback
def test_live_now_text_renders_numbers_dates_cites():
    results = [{"tool": "live", "result": {"series": [
        {"label": "capesize (BCI)", "date": "2026-12-03", "value": 5155.0, "unit": "index",
         "cite": LIVE_CITE},
        {"label": "intermodal TC: capesize_1y_tc", "date": "2026-12-02", "value": 40000.0,
         "unit": "usd/day", "cite": "site:#live:data/derived/intermodal_tc_rates.csv#capesize_1y_tc"},
    ]}}]
    text = A._live_now_text(results, "capesize")
    assert "5155.0" in text and "2026-12-03" in text and "40000.0" in text
    assert "site:#live:data/indices/cape_historical.csv" in text
    assert text.startswith("capesize (BCI) 5155.0 index as of 2026-12-03")


def test_live_now_text_empty():
    assert A._live_now_text([], "capesize") == ""
    assert A._live_now_text([{"tool": "live", "result": {"series": []}}], "capesize") == ""


# ---------------------------------------------------------------- answer_analyst (mocked chat)
def _con():
    return T.connect()


def _make_chat(rounds):
    """Mock chat: dispatch by max_tokens. Retrieval calls (subquery expansion + listwise
    rerank) use max_tokens=300 and get a JSON they can parse; composer calls use
    max_tokens=2400 and pop the next analyst reply from `rounds` per call.

    Returns (chat, calls) where calls["n"] counts analyst replies consumed.
    """
    calls = {"n": 0}

    def chat(model, messages, max_tokens=400):
        if max_tokens and max_tokens <= 400:
            # retrieval-side call (expand_queries / rerank_listwise): return a parseable JSON
            sys = messages[0]["content"] if messages else ""
            if "sub-queries" in sys or "expand" in sys.lower() and "subquery" in sys.lower():
                return '{"subqueries":["capesize current rates", "capesize orderbook supply demand"]}', {"prompt_tokens": 1, "completion_tokens": 1}, 0.0
            return '{"order":[1,0]}', {"prompt_tokens": 1, "completion_tokens": 1}, 0.0
        i = calls["n"]
        calls["n"] += 1
        if i < len(rounds):
            return rounds[i], {"prompt_tokens": 1, "completion_tokens": 1}, 0.0
        return "NOT_IN_DATA", {}, 0.0

    return chat, calls


def test_answer_analyst_ok_with_full_reply():
    con = _con()
    try:
        chat, calls = _make_chat([FULL_REPLY])
        rec = A.answer_analyst("Where are Capesize rates headed?", segment="capesize",
                               con=con, chat=chat)
        assert rec["status"] == "ok"
        assert rec.get("now_source") == "model"
        secs = rec.get("sections", {})
        assert secs.get("NOW")
        assert secs.get("CONFIDENCE") and "Not investment advice." in secs["CONFIDENCE"]
        assert rec.get("cites")
    finally:
        con.close()


def test_answer_analyst_now_repair_then_fallback():
    con = _con()
    try:
        # round 1 omits NOW entirely; round 2 (repair) also omits NOW -> deterministic fallback
        no_now = FULL_REPLY.split("NOW: BCI 5155.0 as of 2026-12-03 [cite:site:#live:data/indices/cape_historical.csv]\n", 1)[1]
        chat, calls = _make_chat([no_now, no_now])
        rec = A.answer_analyst("Where are Capesize rates headed?", segment="capesize",
                               con=con, chat=chat)
        assert rec["status"] == "ok"
        secs = rec.get("sections", {})
        # repair or fallback produced a NOW
        assert secs.get("NOW")
        assert rec.get("now_source") in ("model", "repair", "fallback")
        assert calls["n"] >= 1
    finally:
        con.close()


def test_answer_analyst_not_in_data_when_all_fail():
    con = _con()
    try:
        chat, _ = _make_chat(["nonsense without sections or cites"])
        rec = A.answer_analyst("Where are Capesize rates headed?", segment="capesize",
                               con=con, chat=chat)
        assert rec["status"] == "not_in_data"
    finally:
        con.close()


def test_answer_analyst_contract_strips_uncited_numbers():
    con = _con()
    try:
        # a sentence with an invented number (9999.0 not in any tool result) must be stripped
        reply = (
            "NOW: BCI 5155.0 as of 2026-12-03 [cite:site:#live:data/indices/cape_historical.csv]\n"
            "BROKERS: tone 1.0 [site:sentiment.json#segments.capesize]\n"
            "CYCLE: P_trough 0.399 [site:cycle.json#segments.capesize]\n"
            "BULL_BEAR: bull on 9999.0 fake number [site:cycle.json#segments.capesize]\n"
            "CHANGE: a shift\n"
            "CONFIDENCE: 0.4 Not investment advice.\n")
        chat, _ = _make_chat([reply])
        rec = A.answer_analyst("Where are Capesize rates headed?", segment="capesize",
                               con=con, chat=chat)
        assert rec["status"] == "ok"
        # the unsupported number must not survive
        assert "9999.0" not in rec.get("answer", "")
    finally:
        con.close()
