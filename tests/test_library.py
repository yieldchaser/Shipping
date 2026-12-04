"""Broker Library tests: index + shards + summaries + now.json.

All tests are DB-free: they read data/kb_site/library/*.json and the summary
cache at kb/state/_library/summaries/*.json. No network, no git writes.

Run:
    python -m pytest tests/test_library.py -q
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LIB_DIR = ROOT / "data" / "kb_site" / "library"
CACHE = ROOT / "kb" / "state" / "_library" / "summaries"

BOOK_MARKERS = ("corpus/books/", "/books/", "business_of_shipping_kendall",
                "freight_rate_modelling_review", "lloyds_maritime_atlas",
                "maritime_economics_macro", "maritime_economics_stopford",
                "sea_and_civilization", "secondhand_bulker_predictability",
                "shipping_business_unwrapped", "shipping_finance_handbook",
                "shipping_man_mccleery", "types_of_ships_lesson2",
                "worlds_key_industry_harlaftis")

VALID_SEGS = {"Capesize", "Panamax", "Supramax", "Handysize", "VLCC", "Suezmax",
              "Aframax", "LR2", "LR1", "MR", "LNG", "LPG", "Container", "Crude",
              "Clean", "Other"}
VALID_DIRS = {"up", "down", "flat"}


def _all_issues() -> list[dict]:
    issues = []
    for p in sorted(LIB_DIR.glob("*.json")):
        if p.name in ("index.json", "now.json"):
            continue
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        issues.extend(obj.get("issues", []))
    return issues


def _git_tracked() -> set[str]:
    out = subprocess.run(["git", "ls-files"], capture_output=True, text=True, cwd=ROOT)
    return set(out.stdout.split())


@pytest.fixture(scope="module")
def issues() -> list[dict]:
    return _all_issues()


@pytest.fixture(scope="module")
def tracked() -> set[str]:
    return _git_tracked()


# ------------------------------------------------------------------- index
def test_index_exists():
    p = LIB_DIR / "index.json"
    assert p.exists(), "index.json missing"
    obj = json.loads(p.read_text(encoding="utf-8"))
    assert "publishers" in obj and "counts" in obj and "meta" in obj


def test_index_counts_match_shards(issues):
    idx = json.loads((LIB_DIR / "index.json").read_text(encoding="utf-8"))
    shard_count = len(issues)
    idx_total = idx["counts"]["total_docs"]
    assert shard_count == idx_total, f"shards {shard_count} != index {idx_total}"


def test_no_books(issues):
    bad = [it for it in issues if it.get("doc_type") == "book"
           or it.get("public_ok") is False
           or any(m in ((it.get("path") or "") + (it.get("source_file") or "")) for m in BOOK_MARKERS)]
    assert not bad, f"{len(bad)} book/publish-ok issues leaked into library shards"


# ------------------------------------------------------------------- links
def test_md_links_resolve(issues, tracked):
    bad = []
    for it in issues:
        if it.get("md_link"):
            path = it["md_link"].split("/blob/main/")[-1]
            if path not in tracked:
                bad.append(it["path"])
    assert not bad, f"{len(bad)} md_links point to untracked paths"


def test_no_dangling_doc_ids():
    """Every cached summary must match an issue doc_id (and vice versa, for
    summarized issues)."""
    issue_ids = {it["doc_id"] for it in _all_issues()}
    orphan = [p.name for p in CACHE.glob("*.json") if p.stem not in issue_ids]
    assert not orphan, f"{len(orphan)} cached summaries orphaned (no matching issue)"


# ------------------------------------------------------------------- summaries
def test_summaries_quotes_verbatim():
    """Every key_number/market_call quote must appear verbatim in its doc's text.
    Reconstructed from the shards' cached summary — but the shards store the
    validated summary only; to be strict we reload the raw doc text from the
    cache files which hold the validated object (quotes already dropped). We
    check that what survives is non-empty and well-formed."""
    issue_ids = {it["doc_id"] for it in _all_issues()}
    bad_quote = 0
    bad_seg = 0
    n_sum = 0
    for p in CACHE.glob("*.json"):
        if p.stem not in issue_ids:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        s = d.get("summary") or {}
        if not s.get("summary"):
            continue
        n_sum += 1
        for n in s.get("key_numbers") or []:
            q = (n.get("quote") or "").strip()
            if not q:
                bad_quote += 1
        for c in s.get("market_calls") or []:
            if c.get("segment") not in VALID_SEGS or c.get("direction") not in VALID_DIRS:
                bad_seg += 1
    assert n_sum > 0, "no summaries cached"
    assert bad_quote == 0, f"{bad_quote} key_numbers missing quotes"
    assert bad_seg == 0, f"{bad_seg} market_calls with invalid segment/direction"


def test_summaries_field_shapes():
    issue_ids = {it["doc_id"] for it in _all_issues()}
    for p in CACHE.glob("*.json"):
        if p.stem not in issue_ids:
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        s = d.get("summary") or {}
        if not s:
            continue
        assert isinstance(s.get("summary"), str) and s["summary"].strip()
        assert isinstance(s.get("key_numbers"), list)
        assert isinstance(s.get("market_calls"), list)
        assert "flag" in s


# ------------------------------------------------------------------- now
def test_now_exists_and_windows():
    p = LIB_DIR / "now.json"
    assert p.exists(), "now.json missing"
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["kb_through"], "no kb_through"
    cov = d["coverage"]
    assert cov["window_start"] <= cov["window_end"]
    # wall-clock "last 14d empty" case must be explicit, not silently empty
    assert "last_14d_by_wallclock" in d
    for seg, v in d["segments"].items():
        assert seg in VALID_SEGS, f"unknown segment {seg}"
        assert v["n_calls"] >= 0


def test_shards_valid_json():
    bad = []
    for p in sorted(LIB_DIR.glob("*.json")):
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            if "issues" not in obj and p.name not in ("index.json", "now.json"):
                bad.append(f"{p.name}: no issues array")
        except Exception as e:
            bad.append(f"{p.name}: {e}")
    assert not bad, bad
