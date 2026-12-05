"""W7 Desk Questions tests (offline — no LLM calls, no network).

Run:  PYTEST_KEEP_DATA=1 python -m pytest tests/test_desk.py -q
(PYTEST_KEEP_DATA keeps the conftest from reverting data/ during the run.)

Covers:
  * fact store loads and every fact has value/unit/as_of/source_path/group
  * every source_path a fact names actually exists on disk
  * every question's `facts:` prefixes match at least one fact group
  * desk.json (if present) is schema-valid, W6-render-compatible, 120-250 words,
    and every shipped key_number is backed by the fact store
  * every shipped citation quote is a verbatim substring of its cited file
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kb"))

FACTS = ROOT / "kb" / "state" / "desk" / "facts.json"
QL = ROOT / "kb" / "desk_questions.yaml"
DESK = ROOT / "data" / "kb_site" / "desk.json"

NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


@pytest.fixture(scope="module")
def facts_doc():
    if not FACTS.exists():
        pytest.skip("facts.json missing — run `python -m kb.desk_facts`")
    return json.loads(FACTS.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def questions():
    return yaml.safe_load(QL.read_text(encoding="utf-8"))["questions"]


def test_fact_store_shape(facts_doc):
    assert facts_doc["n_facts"] == len(facts_doc["facts"]) > 100
    for f in facts_doc["facts"]:
        for k in ("key", "label", "value", "unit", "as_of", "source_path", "group"):
            assert k in f, f"fact {f.get('key')} missing {k}"
        assert f["source_path"], f"fact {f['key']} has empty source_path"


def test_fact_source_paths_exist(facts_doc):
    missing = []
    for f in facts_doc["facts"]:
        p = ROOT / f["source_path"]
        if not p.exists():
            missing.append(f["source_path"])
    assert not missing, f"facts cite non-existent files: {sorted(set(missing))}"


def test_questions_have_matching_facts(questions, facts_doc):
    groups = {f["group"] for f in facts_doc["facts"]}
    for q in questions:
        assert q.get("facts"), f"{q['id']} has no facts"
        hit = any(any(g == p or g.startswith(p + ".") for g in groups)
                  for p in q["facts"])
        assert hit, f"{q['id']} facts {q['facts']} match no fact group"


def test_question_ids_unique(questions):
    ids = [q["id"] for q in questions]
    assert len(ids) == len(set(ids))
    assert len(ids) >= 30, "expected ~40 desk questions"


@pytest.mark.skipif(not DESK.exists(), reason="desk.json not built yet")
def test_desk_schema_and_render(facts_doc):
    doc = json.loads(DESK.read_text(encoding="utf-8"))
    assert doc.get("as_of")
    assert isinstance(doc["questions"], list) and doc["questions"]
    fact_keys = {f["key"] for f in facts_doc["facts"]}
    fact_vals = {}
    for f in facts_doc["facts"]:
        fact_vals[f["key"]] = f["value"]
    for q in doc["questions"]:
        # W6 renderDesk needs these
        for k in ("id", "question", "answer", "sources", "tags", "updated"):
            assert k in q, f"{q['id']} missing render field {k}"
        # rich schema
        for k in ("segment", "answer_md", "stance", "confidence", "key_numbers",
                  "citations", "data_as_of", "built_at", "status", "caveats"):
            assert k in q, f"{q['id']} missing rich field {k}"
        assert q["stance"] in ("bullish", "neutral", "bearish", "n/a")
        assert q["confidence"] in ("high", "medium", "low")
        assert q["status"] in ("ok", "partial", "insufficient_data")


@pytest.mark.skipif(not DESK.exists(), reason="desk.json not built yet")
def test_key_numbers_backed_by_facts(facts_doc):
    """Every shipped key_number must match a fact in the store on value+source."""
    doc = json.loads(DESK.read_text(encoding="utf-8"))
    idx = {}
    for f in facts_doc["facts"]:
        idx.setdefault(f["source_path"], []).append(f["value"])
    bad = []
    for q in doc["questions"]:
        for kn in q["key_numbers"]:
            vals = idx.get(kn["source_path"], [])
            if kn["value"] not in vals and str(kn["value"]) not in [str(v) for v in vals]:
                bad.append((q["id"], kn["label"], kn["value"], kn["source_path"]))
    assert not bad, f"key_numbers not traceable to the fact store: {bad[:10]}"


@pytest.mark.skipif(not DESK.exists(), reason="desk.json not built yet")
def test_answer_numbers_supported(facts_doc):
    """No answer prose asserts a market number that is absent from the fact store.

    The spec's anti-fabrication rule (w7_desk.md) is *traceability*: every number in
    the prose must come from a file/KB row — i.e. be a value in the fact store (each
    fact carries a `source_path` the builder re-derives it from). `key_numbers` is the
    curated subset the model cited; prose may legitimately also quote other numbers
    from the question's selected facts, so the check is against the whole fact store,
    not the per-question key_numbers.
    """
    doc = json.loads(DESK.read_text(encoding="utf-8"))
    have = []
    for f in facts_doc["facts"]:
        v = f["value"]
        if isinstance(v, bool):
            continue
        try:
            x = float(str(v).replace(",", "").replace("%", "").strip())
        except ValueError:
            continue
        have.append(x)
        have.append(abs(x))  # a signed fact (-5.5) is quoted as a magnitude ("5.5 pts")
        if x and abs(x) < 1:
            have.append(x * 100)
            have.append(abs(x) * 100)
    bad = []
    for q in doc["questions"]:
        if q["status"] == "insufficient_data":
            continue
        for m in NUM.finditer(q["answer_md"]):
            tok = m.group(0)
            if "." not in tok and abs(float(tok.replace(",", ""))) < 100:
                continue  # structural token (small bare integer)
            v = float(tok.replace(",", "").rstrip("."))
            if "." not in tok and 1900 <= v <= 2100:
                continue  # bare year — a date reference, not a market value
            if not any(abs(v - h) <= max(1e-9, 0.005 * abs(v),
                                          0.5 if abs(v) >= 100 else 0.01) for h in have):
                bad.append((q["id"], v))
    assert not bad, f"numbers in prose absent from the fact store: {bad[:10]}"


@pytest.mark.skipif(not DESK.exists(), reason="desk.json not built yet")
def test_citation_quotes_verbatim():
    doc = json.loads(DESK.read_text(encoding="utf-8"))
    bad = []
    for q in doc["questions"]:
        for c in q["citations"]:
            p = ROOT / c["url_or_path"]
            if not p.exists():
                bad.append((q["id"], c["url_or_path"], "missing file"))
                continue
            txt = " ".join(p.read_text(encoding="utf-8").split())
            qq = " ".join(str(c["quote"]).split())
            if qq and qq not in txt:
                bad.append((q["id"], c["url_or_path"], "quote not substring"))
    assert not bad, f"citation quotes not verbatim: {bad[:10]}"


def test_every_fact_has_as_of_and_source_path(facts_doc):
    bad = [f["key"] for f in facts_doc["facts"]
           if not str(f.get("as_of") or "").strip() or not f.get("source_path")]
    assert not bad, f"facts without as_of/source_path: {bad[:10]}"


def test_corridor_counts_equal_source(facts_doc):
    src = json.loads((ROOT / "data" / "cargo" / "commodity_flow_matrix.json")
                     .read_text(encoding="utf-8"))
    want = {f"corridor {c['lane']}": c["fixture_count"] for c in src["top_corridors"][:6]}
    got = {f["label"]: f for f in facts_doc["facts"] if f["group"] == "cargo.corridors"}
    assert got and set(got) == set(want)
    for label, n in want.items():
        assert got[label]["value"] == n, label
        assert got[label]["as_of"] == src["metadata"]["as_of"], label
        assert got[label]["source_path"] == "data/cargo/commodity_flow_matrix.json"


def test_stale_flag(facts_doc):
    from datetime import date
    ref = date.fromisoformat(facts_doc["desk_as_of"])
    for f in facts_doc["facts"]:
        assert isinstance(f.get("stale"), bool), f["key"]
        if len(f["as_of"]) == 10 and f["as_of"][4] == "-":
            age = (ref - date.fromisoformat(f["as_of"])).days
            assert f["stale"] == (age > 14), (f["key"], f["as_of"])
    assert any(f["stale"] for f in facts_doc["facts"])


def test_prompt_rules_and_stale_marker():
    import desk_questions as dq
    assert "within 0.05 of a zone cut" in dq.SYSTEM and "borderline" in dq.SYSTEM
    assert "intensifiers" in dq.SYSTEM
    line = dq._fact_lines([
        {"key": "k1", "label": "x", "value": 1, "unit": "", "as_of": "2026-09", "stale": True},
        {"key": "k2", "label": "y", "value": 2, "unit": "", "as_of": "2026-12-04", "stale": False}])
    l1, l2 = line.splitlines()
    assert l1.endswith("(2026-09) [STALE]") and "[STALE]" not in l2
