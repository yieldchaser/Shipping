"""Tests for scripts/sentiment/units.py (W1 stage 1).

Run:  python -m pytest tests/test_sentiment_units.py -q
(note: do NOT run full pytest in this repo — conftest reverts data dirs.)
"""
import re
from pathlib import Path

import pandas as pd

from scripts.sentiment.units import (
    _split_affinity,
    _split_gibson,
    _split_intermodal,
    _split_md_by_heading,
    _split_star_asia,
    _split_xclusiv,
    _vessel_in_text,
    build_fearnleys_api,
    seg_from_text,
)

REPO = Path(__file__).resolve().parent.parent


def _read_sample(*parts: str) -> str:
    p = REPO.joinpath(*parts)
    return p.read_text(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------------------
# seg_from_text
# ---------------------------------------------------------------------------
def test_seg_from_text_labels():
    assert seg_from_text("## Capesize") == "Capesize"
    assert seg_from_text("#### Panamax / Kamsarmax:") == "Panamax"
    assert seg_from_text("**VLCC:**") == "VLCC"
    assert seg_from_text("### Dry Bulk Freight") is None  # not a segment itself
    assert seg_from_text("### Crude Oil") is None


# ---------------------------------------------------------------------------
# vessel-in-text
# ---------------------------------------------------------------------------
def test_vessel_in_text_plural():
    assert _vessel_in_text("VLCCs have softened") == "VLCC"
    assert _vessel_in_text("Suezmaxes came under pressure") == "Suezmax"
    assert _vessel_in_text("Aframaxes firmed") == "Aframax"
    assert _vessel_in_text("MRs were busier") == "MR/LR1"
    assert _vessel_in_text("Kamsarmaxes steady") == "Panamax"
    assert _vessel_in_text("no vessel named") is None


# ---------------------------------------------------------------------------
# splitters on real corpus files (anti-fabrication: real data, real yields)
# ---------------------------------------------------------------------------
def test_split_md_by_heading_baltic():
    files = sorted((REPO / "data/extracted/md/baltic/dry/2026").glob("*.md"))
    if not files:
        return
    units = _split_md_by_heading(files[-1].read_text(encoding="utf-8", errors="replace"))
    assert len(units) >= 3
    for u in units:
        assert u["segment"] in ("Capesize", "Panamax", "Supramax", "Handysize")


def test_split_star_asia_2026():
    files = sorted((REPO / "data/extracted/md/star_asia/2026").glob("*.md"))
    if not files:
        return
    units = _split_star_asia(files[-1].read_text(encoding="utf-8", errors="replace"))
    assert len(units) >= 3
    segs = {u["segment"] for u in units}
    assert segs <= {"Capesize", "Panamax", "Supramax", "Handysize", "VLCC",
                    "Suezmax", "Aframax", "MR/LR1", "LNG", "LPG", "Containers"}


def test_split_star_asia_2022_h4():
    files = sorted((REPO / "data/extracted/md/star_asia/2022").glob("*.md"))
    if not files:
        return
    units = _split_star_asia(files[0].read_text(encoding="utf-8", errors="replace"))
    assert len(units) >= 3


def test_split_gibson():
    files = sorted((REPO / "data/extracted/md/gibson/2026").glob("*.md"))
    if not files:
        return
    units = _split_gibson(files[-1].read_text(encoding="utf-8", errors="replace"))
    assert len(units) >= 5
    for u in units:
        assert u["text"]  # non-empty
        assert re.search(r"\bvlccs?\b|\bsuezmax(?:es)?\b|\baframax(?:es)?\b|\bmrs?\b|\blr1s?\b|\blr2s?\b|\bhandy(?:es)?\b",
                         u["text"], re.I)


def test_split_affinity():
    files = sorted((REPO / "data/extracted/md/affinity/2026").glob("*.md"))
    if not files:
        return
    units = _split_affinity(files[-1].read_text(encoding="utf-8", errors="replace"))
    assert len(units) >= 4
    for u in units:
        assert u["segment"] in ("VLCC", "Suezmax", "Aframax", "MR/LR1", "Handysize")


def test_split_intermodal():
    files = sorted((REPO / "data/extracted/md/intermodal/2026").glob("*.md"))
    if not files:
        return
    units = _split_intermodal(files[-1].read_text(encoding="utf-8", errors="replace"))
    assert len(units) >= 4
    for u in units:
        assert u["segment"] in ("Capesize", "Panamax", "Supramax", "Handysize",
                                "VLCC", "Suezmax", "Aframax", "MR/LR1")


def test_split_xclusiv():
    files = sorted((REPO / "data/extracted/md/xclusiv/2026").glob("*.md"))
    if not files:
        return
    units = _split_xclusiv(files[-1].read_text(encoding="utf-8", errors="replace"))
    assert len(units) >= 4


# ---------------------------------------------------------------------------
# Fearnleys API units
# ---------------------------------------------------------------------------
def test_fearnleys_api_counts():
    units = build_fearnleys_api()
    assert len(units) > 4000
    segs = {u["segment"] for u in units}
    assert "VLCC" in segs and "LPG" in segs and "S&P" in segs
    # no duplicates on (segment, norm_ws(text))
    keys = [(u["segment"], re.sub(r"\s+", " ", u["text"]).strip().lower()) for u in units]
    assert len(keys) == len(set(keys))


# ---------------------------------------------------------------------------
# built parquet (end-to-end stage-1 artifact)
# ---------------------------------------------------------------------------
def test_units_parquet_has_expected_shape():
    p = REPO / "data/sentiment/units.parquet.gz"
    if not p.exists():
        return
    df = pd.read_parquet(p)
    assert len(df) > 15000
    assert {"source", "issue_date", "segment", "text", "source_ref"}.issubset(df.columns)
    # every text >= 5 words (Fearnleys API floor; MD sources use >= 8)
    assert (df["text"].map(lambda t: len(str(t).split())) >= 5).all()
