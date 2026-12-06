"""Stage 1: build "units" = (source, issue_date, segment, text, source_ref).

Segments: Capesize, Panamax, Supramax, Handysize, VLCC, Suezmax, Aframax,
MR/LR1, LNG, LPG, Containers, S&P, Demolition/Scrap.

Sources:
  (a) Fearnleys API comments (data/derived/fearnleys_broker_comments.csv),
      segment from comment_type, deduped on (segment, normalised text).
  (b) Rule-based segment splitting of other broker reports' extracted text.

Run: python -m scripts.sentiment.units [--source SOURCE] [--all]
Writes data/sentiment/units.parquet.gz (and units.jsonl.gz for humans).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import pandas as pd

from scripts.sentiment.common import (
    REPO, OUT, SEG_ALIASES, SEGMENT_FILTER, SOURCE_NAMES,
    clean_text, norm_ws, parse_md_date, json_dump,
)

MD = REPO / "data" / "extracted" / "md"

# comment_type -> segment (Fearnleys API).
FEARNLEYS_API_MAP = {
    "Capesize Weekly Comment": "Capesize",
    "Panamax Weekly Comment": "Panamax",
    "Supramax Weekly Comment": "Supramax",
    "VLCC Weekly Comment": "VLCC",
    "Suezmax Weekly Comment": "Suezmax",
    "Aframax Weekly Comment": "Aframax",
    "LNG Market Report": "LNG",
    "Gas Market Weekly Comment - Eastern Market": "LPG",
    "Gas Market Weekly Comment - Western Market": "LPG",
    "Chartering Weekly Comment": "LPG",   # VLGC chartering (see inspect 5)
    "SnP Weekly Comment": "S&P",
}

# Trend label map: free gold labels, native polarity.
TREND_MAP = {
    "firm": 1, "firmer": 1, "increasing": 1, "active": 1, "topped": -1,
    "steady": 0, "stable": 0, "moderate": 0, "date sensitive": 0, "needs test": 0,
    "slow": -1, "soft": -1, "softer": -1,
}

# DROP these comment types (not segment commentary).
DROP_COMMENT_TYPES = {
    "Other Activity", "Tank Activity", "LNG Activity", "LPG Activity",
    "Dry Bulk Activity", "Container Activity", "Daily BLPG Report",
    "Gas Market Report", "Newbuilding",
}


def _heading_text(line: str) -> str:
    """Strip markdown heading markers and **bold**."""
    t = re.sub(r"^#{1,6}\s*", "", line).strip()
    t = re.sub(r"\*\*", "", t)
    t = re.sub(r"[#*]", "", t)
    return t.strip(" :.")


def seg_from_text(t: str) -> str | None:
    """Map a heading / bold label to a canonical segment, or None."""
    t = re.sub(r"^#{1,6}\s*", "", t)
    t = re.sub(r"\*\*", "", t)
    t = re.sub(r"[#*]", "", t)
    t = t.strip(" :.,/")
    if not t:
        return None
    t = t.lower()
    # strip a trailing "market"/"freight"/"sector" and regional prefixes
    t = re.sub(r"\b(market|freight|sector|commentary|comments)\b", "", t)
    t = re.sub(r"\b(atlantic|pacific|east|west|north|south|med|usg|meg|asia|far east)\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    # exact aliases first
    if t in SEG_ALIASES:
        return SEG_ALIASES[t]
    # "Kamsarmax / Panamax", "Ultramax / Supramax" -> the broad segment
    for token in t.replace("/", " ").split():
        if token in SEG_ALIASES:
            return SEG_ALIASES[token]
    # composite "Capesize / Panamax" style
    if "panamax" in t:
        return "Panamax"
    if "capesize" in t:
        return "Capesize"
    if "supramax" in t:
        return "Supramax"
    if "handysize" in t:
        return "Handysize"
    if "suezmax" in t:
        return "Suezmax"
    if "vlcc" in t:
        return "VLCC"
    if "aframax" in t:
        return "Aframax"
    if "lng" in t:
        return "LNG"
    if "lpg" in t or "vlgc" in t:
        return "LPG"
    if "container" in t:
        return "Containers"
    if "sale" in t or "secondhand" in t or "s&p" in t:
        return "S&P"
    if "demolition" in t or "scrap" in t or "recycling" in t:
        return "Demolition/Scrap"
    if "clean" in t:
        return "MR/LR1"
    return None


# Bold-label pattern used by Star Asia ("**Capesize:** ...") and Xclusiv ("Capesize: ...").
BOLD_LABEL_RE = re.compile(r"^\*\*(?P<label>[^*:]{2,40}?):\*\*\s*(?P<text>.*)", re.S)
INLINE_LABEL_RE = re.compile(r"^(?P<label>[A-Z][A-Za-z /]{2,30}):\s*(?P<text>.*)", re.S)

# Lines that are tables, images, charts, footers — not commentary.
_TABLEISH = re.compile(r"^\s*\|.*\|\s*$")
_META = re.compile(r"^\s*(chart|figure|image|logo|page|source|tag|tags|rate|price|period|link|data|indicator|indices|index)\b", re.I)
_SHORT = re.compile(r"^\s*(>\s*)?[*`_\-—–•#\s]{0,4}$")


def _is_noise(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if _TABLEISH.match(s):
        return True
    if s.startswith(">") and ("chart" in s.lower() or "not transcribed" in s.lower() or "not reproduced" in s.lower()):
        return True
    if s.startswith("!["):
        return True
    if _SHORT.match(s):
        return True
    if _META.match(s) and len(s.split()) < 6:
        return True
    return False


def _split_md_by_heading(text: str) -> list[dict]:
    """Split one source's MD text into (segment, paragraph) units by headings.

    Returns a list of dicts {segment, text}.
    """
    lines = text.splitlines()
    units = []
    current = []
    cur_seg = None
    # Header at the top of the body after frontmatter
    body_start = 0
    for i, l in enumerate(lines[:40]):
        if l.strip() == "---":
            body_start = i + 1
    # First non-marker line
    for i in range(body_start, len(lines)):
        l = lines[i]
        h = re.match(r"^(#{1,6})\s+(.+)$", l)
        if h:
            seg = seg_from_text(h.group(2))
            if seg:
                # flush previous
                if cur_seg and current:
                    t = " ".join(x.strip() for x in current if x.strip() and not _is_noise(x)).strip()
                    if len(t.split()) >= 8:
                        units.append({"segment": cur_seg, "text": t})
                cur_seg = seg
                current = []
                continue
            else:
                # non-segment heading: flush current, then treat the heading as noise
                if cur_seg and current:
                    t = " ".join(x.strip() for x in current if x.strip() and not _is_noise(x)).strip()
                    if len(t.split()) >= 8:
                        units.append({"segment": cur_seg, "text": t})
                cur_seg = None
                current = []
                continue
        else:
            bm = BOLD_LABEL_RE.match(l)
            if bm and not cur_seg:
                seg = seg_from_text(bm.group("label"))
                if seg:
                    cur_seg = seg
                    current = [bm.group("text")]
                    continue
            current.append(l)
    # flush tail
    if cur_seg and current:
        t = " ".join(x.strip() for x in current if x.strip() and not _is_noise(x)).strip()
        if len(t.split()) >= 8:
            units.append({"segment": cur_seg, "text": t})
    return units


def _split_star_asia(text: str) -> list[dict]:
    """Star Asia: "Segment Highlights" with **Capesize:** labels (2026+), or
    "#### Capesize:" H4 labels (2022-2025). Old issues have no per-segment
    paragraphs before 2022."""
    units = []

    def flush(seg, buf):
        if seg and buf:
            t = " ".join(x.strip() for x in buf if x.strip() and not _is_noise(x)).strip()
            if len(t.split()) >= 8:
                units.append({"segment": seg, "text": t})

    # 2026+ : "## Segment Highlights" with **Capesize:** labels.
    m = re.search(r"##\s+Segment Highlights(.*?)(?=\n##\s|$)", text, re.S)
    if m:
        body = m.group(1)
        parts = re.split(r"(\*\*[^*:]{2,40}?:\*\*)", body)
        seg = None
        buf = []
        for part in parts:
            if not part.strip():
                continue
            bm = re.match(r"^\*\*(.+?):\*\*\s*$", part)
            if bm:
                s = seg_from_text(bm.group(1))
                if s:
                    flush(seg, buf)
                    seg = s
                    buf = []
                    continue
            if seg:
                buf.append(part)
        flush(seg, buf)
        return units

    # 2022-2025: "#### Capesize:" / "#### Panamax / Kamsarmax:" H4 labels.
    seg = None
    buf = []
    for l in text.splitlines():
        s = l.strip()
        hm = re.match(r"^#{1,4}\s+(.+?):\s*$", s)
        if hm:
            cand = seg_from_text(hm.group(1))
            if cand and cand not in ("Demolition/Scrap", "S&P"):
                flush(seg, buf)
                seg = cand
                buf = []
                continue
            # non-segment heading flushes the running segment
            flush(seg, buf)
            seg = None
            buf = []
            continue
        hd = re.match(r"^#{1,4}\s+(.+)$", s)
        if hd and hd.group(1).lower() in ("dry bulk", "tankers"):
            flush(seg, buf)
            seg = None
            buf = []
            continue
        if seg:
            buf.append(s)
    flush(seg, buf)
    return units


def _split_xclusiv(text: str) -> list[dict]:
    """Xclusiv: "### Dry Bulk Freight" / "### Tanker Freight" then "Capesize: ..." labels."""
    units = []
    m = re.search(r"### Dry Bulk Freight(.*?)(?=\n### |\n## )", text, re.S)
    tank = re.search(r"### Tanker Freight(.*?)(?=\n### |\n## )", text, re.S)
    for blob in (m.group(1) if m else "", tank.group(1) if tank else ""):
        if not blob.strip():
            continue
        # split on "Label:" at line start
        parts = re.split(r"\n(?=[A-Z][A-Za-z /]+:)", blob)
        for part in parts:
            if not part.strip():
                continue
            lm = re.match(r"^([A-Z][A-Za-z /]+):\s*(.*)", part.strip(), re.S)
            if lm:
                seg = seg_from_text(lm.group(1))
                t = lm.group(2).strip()
                if seg and len(t.split()) >= 8:
                    units.append({"segment": seg, "text": t})
    return units


def _split_gibson(text: str) -> list[dict]:
    """Gibson: sections Crude Oil / Clean Products / Dirty Products, then regional
    subheads; each paragraph is a unit with the vessel type named mid-paragraph
    (e.g. "The AG/Red Sea VLCC market started the week ...")."""
    units = []
    # Cut at "## Rates & Bunkers" (tables)
    text = re.split(r"\n## Rates & Bunkers\b", text)[0]

    def para_seg(top: str | None, s: str) -> str | None:
        low = s.lower()
        if top == "crude oil":
            if re.search(r"\bvlccs?\b", low):
                return "VLCC"
            if re.search(r"\bsuezmax(?:es)?\b", low):
                return "Suezmax"
            if re.search(r"\baframax(?:es)?\b", low):
                return "Aframax"
            return None
        if top == "clean products":
            if re.search(r"\bhandy(?:es)?\b", low):
                return "Handysize"
            if re.search(r"\blr1s?\b|\blr2s?\b|\bmrs?\b|\bproduct\b", low):
                return "MR/LR1"
            return None
        if top == "dirty products":
            if re.search(r"\bmrs?\b|\bpanamax(?:es)?\b", low):
                return "MR/LR1"
            if re.search(r"\bhandy(?:es)?\b", low):
                return "Handysize"
            return None
        return None

    top: str | None = None
    cur: str | None = None
    buf: list[str] = []

    def flush():
        nonlocal cur, buf
        if cur and buf:
            t = " ".join(x.strip() for x in buf if x.strip() and not _is_noise(x)).strip()
            if len(t.split()) >= 8:
                units.append({"segment": cur, "text": t})
        buf = []

    for l in text.splitlines():
        s = l.strip()
        h = re.match(r"^(#{1,4})\s+(.+)$", s)
        if h:
            level = len(h.group(1))
            title = _heading_text(h.group(2)).lower()
            if level == 2:
                # top-level section
                flush()
                top = title if title in ("crude oil", "clean products", "dirty products") else None
                cur = None
            else:
                # regional subhead: paragraphs inside classify themselves
                flush()
                cur = None
            continue
        if not s or _is_noise(l):
            continue
        seg = para_seg(top, s)
        if seg:
            if cur is not None and seg != cur:
                flush()
            cur = seg
        buf.append(s)
    flush()
    return units


def _split_affinity(text: str) -> list[dict]:
    """Affinity: "### Crude Tanker Comments" / "### Product Tanker Comments",
    each paragraph is a unit with vessel named in the first sentence."""
    units = []
    # NB: the BDA table sits BEFORE the commentary, so no cut here.
    crude = re.search(r"### Crude Tanker Comments(.*?)(?=\n### |\n## |$)", text, re.S)
    prod = re.search(r"### Product Tanker Comments(.*?)(?=\n### |\n## |$)", text, re.S)
    for blob in (crude.group(1) if crude else "", prod.group(1) if prod else ""):
        cur = None
        for para in re.split(r"\n\s*\n", blob):
            para = para.strip()
            if not para or _is_noise(para):
                continue
            t = re.sub(r"\s+", " ", para)
            seg = _vessel_in_text(t)
            if not seg:
                seg = cur  # follow-on paragraph inherits the section vessel
            if seg and len(t.split()) >= 8:
                cur = seg
                units.append({"segment": seg, "text": t})
    return units


def _split_intermodal(text: str) -> list[dict]:
    """Intermodal: dry-bulk and tanker chartering paragraphs keyed by vessel in text."""
    units = []
    # NB: no upfront cut — Baltic Indices / Market Values come BEFORE chartering.
    # Find the "Dry Bulk Chartering" paragraph blob and "Tanker Chartering" blob.
    # Old issues (pre-2025-10) use "# Intermodal Dry Bulk Market ## Chartering" /
    # "# Intermodal Tanker Market ## Chartering" instead.
    dry = re.search(r"## Dry Bulk Chartering\s*(.*?)(?=\n## |\n# )", text, re.S)
    tank = re.search(r"## Tanker Chartering\s*(.*?)(?=\n## |\n# )", text, re.S)
    # Old issues (pre-2025-10): "# Intermodal Dry Bulk Market ... ## Chartering"
    # (2021-2023) or "# Dry Bulk Market / # Tanker Market" (2024-2025).
    if not dry or not tank:
        old_dry = re.search(r"# (?:Intermodal )?Dry Bulk Market(?:(?!\n# ).)*\n## Chartering\s*(.*?)(?=\n## |\n# )", text, re.S)
        old_tank = re.search(r"# (?:Intermodal )?Tanker Market(?:(?!\n# ).)*\n## Chartering\s*(.*?)(?=\n## |\n# )", text, re.S)
        if not dry and old_dry:
            dry = old_dry
        if not tank and old_tank:
            tank = old_tank
    for blob in (dry.group(1) if dry else "", tank.group(1) if tank else ""):
        for para in re.split(r"\n\s*\n", blob):
            para = para.strip()
            if not para or _is_noise(para) or para.lower().startswith("market insight"):
                continue
            t = re.sub(r"\s+", " ", para)
            seg = _vessel_in_text(t)
            if seg and len(t.split()) >= 8:
                units.append({"segment": seg, "text": t})
    return units


def _vessel_in_text(t: str) -> str | None:
    low = t.lower()
    # order matters: LR2 before MR, Kamsarmax before Panamax, etc. `s?` catches
    # plurals (VLCCs, MRs); `(?:es)?` catches Suezmaxes/Aframaxes/Panamaxes.
    if re.search(r"\bcapesizes?\b", low):
        return "Capesize"
    if re.search(r"\bkamsarmax(?:es)?\b", low) or re.search(r"\bpanamax(?:es)?\b", low):
        return "Panamax"
    if re.search(r"\bultramax(?:es)?\b", low) or re.search(r"\bsupramax(?:es)?\b", low):
        return "Supramax"
    if re.search(r"\bhandysize(s)?\b|\bhandymax(?:es)?\b|\bhandy(?:es)?\b", low):
        return "Handysize"
    if re.search(r"\bvlccs?\b", low):
        return "VLCC"
    if re.search(r"\bsuezmax(?:es)?\b", low):
        return "Suezmax"
    if re.search(r"\baframax(?:es)?\b", low):
        return "Aframax"
    if re.search(r"\blr2s?\b", low):
        return "Aframax"
    if re.search(r"\blr1s?\b|\bmrs?\b", low):
        return "MR/LR1"
    if re.search(r"\blngs?\b", low):
        return "LNG"
    if re.search(r"\blpgs?\b|\bvlgcs?\b", low):
        return "LPG"
    if re.search(r"\bcontainers?\b", low):
        return "Containers"
    if re.search(r"\bsale and purchase\b|\bsecondhand\b|\bs&p\b", low):
        return "S&P"
    if re.search(r"\bdemolition\b|\bscrap\b", low):
        return "Demolition/Scrap"
    return None


_PROSE_KEEP = ("Capesize", "Panamax", "Supramax", "Handysize", "VLCC", "Suezmax", "Aframax", "MR/LR1", "LNG", "LPG",
               "Containers", "S&P", "Demolition/Scrap")


_VESSEL_PATS = [
    ("Capesize", r"\bcapesizes?\b|\bcapes\b|\bnewcastlemax(?:es)?\b"),
    ("Panamax", r"\bkamsarmax(?:es)?\b|\bpanamax(?:es)?\b"),
    ("Supramax", r"\bultramax(?:es)?\b|\bsupramax(?:es)?\b|\bsupras?\b"),
    ("Handysize", r"\bhandysizes?\b|\bhandymax(?:es)?\b|\bhandy(?:ies|es)?\b"),
    ("VLCC", r"\bvlccs?\b"),
    ("Suezmax", r"\bsuezmax(?:es)?\b"),
    ("Aframax", r"\baframax(?:es)?\b|\blr2s?\b"),
    ("MR/LR1", r"\blr1s?\b|\bmrs?\b"),
    ("LNG", r"\blngs?\b"),
    ("LPG", r"\blpgs?\b|\bvlgcs?\b"),
    ("Containers", r"\bcontainer(?:ship)?s?\b"),
]


def _vessel_first(t: str) -> str | None:
    """The vessel class named first in the text (the paragraph's subject), unlike
    _vessel_in_text which checks classes in a fixed order."""
    best = None
    for seg, pat in _VESSEL_PATS:
        m = re.search(pat, t, re.I)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), seg)
    return best[1] if best else None


# Paragraphs that are not freight commentary: ship sales and orders, scrap prices,
# stock-market wrap-ups. Skipped by the complement pass (the scorer would give them
# no freight view anyway, and their vessel class is usually the asset sold).
_NOT_FREIGHT = re.compile(
    r"\b(?:sold|reported sold|en bloc|placed an order|ordered|inked|newbuild\w*|resales?|ldt|recycl\w*|demo(?:lition)? market"
    r"|dow jones|nasdaq|s&p 500|ftse|nikkei|basis points|interest rates?)\b", re.I)


def _key(t: str) -> str:
    return re.sub(r"[^a-z]", "", t.lower())


def _complement(raw: str, units: list[dict], generic: str | None = None) -> list[dict]:
    """Prose paragraphs the source's own splitter did not keep (its format only
    matches part of the report): add them by the class they name first."""
    have = " ".join(_key(u["text"]) for u in units)
    extra = []
    for u in _split_prose(raw, inherit=False, generic=generic, first=True):
        k = _key(u["text"])[:60]
        if not k or k in have or _NOT_FREIGHT.search(u["text"]):
            continue
        extra.append(u)
        have += " " + _key(u["text"])
    return extra


def _split_prose(text: str, inherit: bool = True, generic: str | None = None, first: bool = False) -> list[dict]:
    """Generic splitter for essay-style and outlook reports (Poten, Signal, Fearnleys
    monthly outlooks, Lion, Clarksons commentary...), where headings rarely name a
    segment. Each prose paragraph (15+ words, not a table or list of numbers) is a unit
    for the vessel class it names, else the class named by the nearest heading above it,
    else the report's dominant class when the report names one at least twice.
    Paragraphs with no class at all (pure macro) are skipped."""
    body = text.split("\n---", 2)[-1] if text.startswith("---") else text
    blocks, head_seg = [], None
    for chunk in re.split(r"\n\s*\n", body):
        lines = [l for l in chunk.splitlines() if l.strip()]
        if not lines:
            continue
        h = re.match(r"^#{1,6}\s+(.+)$", lines[0].strip())
        if h:
            head_seg = seg_from_text(h.group(1)) or _vessel_in_text(h.group(1))
            lines = lines[1:]
        para = re.sub(r"\s+", " ", " ".join(l.strip() for l in lines if not l.lstrip().startswith(("|", "!", "<", "```"))
                                             and not _is_noise(l))).strip()
        para = re.sub(r"^[-*>]\s+", "", para)
        if re.search(r"Interactive Data & Source|^\**(?:Figure|Exhibit|Chart|Table) \d|> Unit:|X-axis:|^\*Source|^\*\"?The Signal Ocean Platform data|best of our knowledge", para):
            continue  # chart captions, data-source notes, disclaimers
        words = para.split()
        if len(words) < 15:
            continue
        digits = sum(ch.isdigit() for ch in para)
        if digits > 0.25 * len(para):  # a row of numbers, not commentary
            continue
        # "Capesize: ... - Panamax: ..." style paragraphs carry one view per segment
        parts = re.split(r"(?:^|\s-\s|\s)(?=\**(?:Capesize|Panamax|Kamsarmax|Supramax|Ultramax|Handysize|VLCC|Suezmax|Aframax)\**\s*(?:SE Africa|[A-Z][a-z]+ )?\s*:)", para)
        parts = [x.strip(" -") for x in parts if len(x.split()) >= 8]
        for x in (parts if len(parts) > 1 else [para]):
            blocks.append((x, head_seg))
    segs = [(_vessel_first(p) if first else _vessel_in_text(p)) for p, _ in blocks]
    named = [s for s in segs if s in _PROSE_KEEP and s not in ("S&P", "Demolition/Scrap")]
    dom = None
    if named and inherit:
        top = max(set(named), key=named.count)
        dom = top if named.count(top) >= 2 else None
    units = []
    for (p, hs), s in zip(blocks, segs):
        sg = s if s in _PROSE_KEEP else (hs if hs in _PROSE_KEEP else dom)
        if not sg and generic and _TANKER_GENERIC.search(p):
            sg = generic  # "the tanker market..." with no class named
        if sg:
            units.append({"segment": sg, "text": p[:1500]})
    return units


# Market-wide tanker commentary that names no vessel class (Poten essays).
_TANKER_GENERIC = re.compile(r"\b(?:crude )?tankers? (?:market|rates?|freight|sector|owners|earnings|demand)\b"
                             r"|\bfreight rates\b.*\btankers?\b|\btankers?\b.*\bfreight rates\b", re.I)


def _split_poten(text: str) -> list[dict]:
    # Poten's benchmark view is crude: market-wide tanker paragraphs count as VLCC
    return _split_prose(text, generic="VLCC")


# Directory -> split function for the sources with rich per-segment prose.
SPLITTERS = {
    "baltic": _split_md_by_heading,
    "banchero_costa": _split_md_by_heading,
    "advanced_shipping": _split_md_by_heading,
    "star_asia": _split_star_asia,
    "xclusiv": _split_xclusiv,
    "gibson": _split_gibson,
    "affinity": _split_affinity,
    "intermodal": _split_intermodal,
    "poten": _split_poten,
    "fearnleys-md": _split_prose,
    "ssy": _split_prose,
    "lion": _split_prose,
}

# Sources whose own splitter misses some report formats (dailies, essays): files that
# yield nothing get a second pass with the generic prose splitter.
PROSE_FALLBACK = {"signal", "breakwave", "baltic", "star_asia", "intermodal", "banchero_costa", "affinity", "gibson",
                  "advanced_shipping", "xclusiv"}

# Sources whose own splitter keeps only the parts of a report that fit its format;
# the prose paragraphs it skipped are added by `_complement`.
COMPLEMENT = PROSE_FALLBACK | {"poten", "fearnleys-md"}  # not the Fearnleys PDF: it repeats the API comments

# Sources handled generically by heading split, with desk dirs.
BALTIC_DESKS = ("dry", "tanker", "gas", "container", "ningbo")


def _iter_md_files(source: str):
    root = MD / source
    if not root.is_dir():
        return
    if source == "baltic":
        for desk in BALTIC_DESKS:
            d = root / desk
            if d.is_dir():
                for p in sorted(d.rglob("*.md")):
                    yield p, f"{source}/{desk}"
    else:
        for p in sorted(root.rglob("*.md")):
            yield p, source


def build_fearnleys_api() -> list[dict]:
    csv = REPO / "data" / "derived" / "fearnleys_broker_comments.csv"
    df = pd.read_csv(csv)
    rows = []
    seen = set()
    for _, r in df.iterrows():
        ct = r["comment_type"]
        if ct in DROP_COMMENT_TYPES:
            continue
        if r["comment_subtype"] == "trend":
            continue
        seg = FEARNLEYS_API_MAP.get(ct)
        if not seg:
            continue
        text = clean_text(str(r["text"]))
        if len(text.split()) < 5:
            continue
        key = (seg, norm_ws(text))
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "source": "Fearnleys",
            "source_ref": f"fearnleys_api:{r['id']}",
            "issue_date": str(r["date"])[:10],
            "segment": seg,
            "text": text,
        })
    return rows


# "Handy" in a tanker report is a product tanker (Handy/MR), not a dry Handysize bulker.
_TANKER_CONTEXT = re.compile(r"\bWS ?\d|worldscale|\bT[CD]\d|\bcpp\b|\bdpp\b|product tankers?|\bLR[12]s?\b|\bMRs?\b", re.I)
_TANKER_WEAK = re.compile(r"\bclean\b|\bdirty\b", re.I)
_DRY_CONTEXT = re.compile(r"\bB?H?SI\b|\bbulk|\bgrains?\b|\bcoal\b|\bore\b|fertili[sz]er|\bsteel\b|\bpetcoke\b|\bsupramax\b|\bultramax\b", re.I)
TANKER_DESKS = {"gibson", "poten", "baltic/tanker"}


def _fix_handy(seg: str, text: str, desk: str) -> str:
    if seg != "Handysize":
        return seg
    if desk in TANKER_DESKS or _TANKER_CONTEXT.search(text) or (_TANKER_WEAK.search(text) and not _DRY_CONTEXT.search(text)):
        return "MR/LR1"
    return seg


# "Panamax" outside the dry-bulk indices: a Panamax tanker = LR1 (clean) or the
# Panamax/DPP class (dirty), both mapped to MR/LR1 like the Handy fix above.
# Worldscale (WS 250) is a tanker-only rate unit: dry bulk never quotes it, so a
# Panamax rate in WS is a Panamax tanker (Carib-USG, Cont-USG dirty runs).
_LR1_CONTEXT = re.compile(r"\bLR1s?\b|\bPanamax tankers?\b|\bproduct tankers?\b|\bCPP\b|\bclean petroleum\b"
                          r"|\bdirty petroleum\b|\bDPP\b|\bT[CD]\d+\b|\bWS\s?\d", re.I)
_LR1_WEAK = re.compile(r"\b(?:clean|dirty) (?:products?|petroleum|tankers?|cargo(?:es)?|tonnes?)\b|\bclean MR[12]?\b", re.I)
# Dry-bulk words that keep a Panamax unit dry-bulk even if a tanker word is nearby.
_DRY_PANAMAX_CONTEXT = re.compile(r"\bP[1-6](?:A|TC)\b|\bBPI\b|\bBaltic Panamax\b|\bKamsarmax(?:es)?\b|\bkmx\b"
                                  r"|\bECSA(?:m)?\b|\bgrains?\b|\bcoal\b|\bore\b|\bfertiliz\w*|\bbauxite\b|\bsupramax\b"
                                  r"|\bultramax\b|\bhandysize\b|\bbulk(?:er)?s?\b|\bBDI\b|\bBPH\b", re.I)
PANAMAX_TANKER_DESKS = TANKER_DESKS | {"baltic/tanker"}


def _fix_panamax(seg: str, text: str, desk: str) -> str:
    if seg != "Panamax":
        return seg
    if _DRY_PANAMAX_CONTEXT.search(text):
        return seg
    if desk in PANAMAX_TANKER_DESKS or _LR1_CONTEXT.search(text) or _LR1_WEAK.search(text):
        return "MR/LR1"
    return seg


def build_source(source: str) -> list[dict]:
    """Build units for a non-fearnleys-api source (rule split)."""
    rows = []
    disp = SOURCE_NAMES.get(source, source)
    for p, desk in _iter_md_files(source):
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        d = parse_md_date(raw)
        if not d:
            # try filename date patterns
            m = re.search(r"(\d{4})-(\d{2})-(\d{2})", p.name)
            if m:
                d = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        if not d:
            continue
        splitter = SPLITTERS.get(source, _split_md_by_heading)
        if source == "baltic":
            # desk determines which split to use; heading split covers all
            pass
        try:
            units = splitter(raw)
        except Exception:
            units = []
        if not units and source in PROSE_FALLBACK:
            units = _split_prose(raw, inherit=False)
        elif source in COMPLEMENT:
            units = units + _complement(raw, units, generic="VLCC" if source == "poten" else None)
        for u in units:
            seg = _fix_handy(u["segment"], u["text"], desk)
            seg = _fix_panamax(seg, u["text"], desk)
            allowed = SEGMENT_FILTER.get(disp)
            if allowed and seg not in allowed:
                continue
            if seg in ("S&P", "Demolition/Scrap") and source not in ("xclusiv", "lion"):
                continue
            t = clean_text(u["text"])
            if len(t.split()) < 8:
                continue
            rows.append({
                "source": disp,
                "source_ref": f"{p.relative_to(MD).as_posix()}",
                "issue_date": d,
                "segment": seg,
                "text": t,
            })
    return rows


def build_demolition(source: str | None = None) -> list[dict]:
    """Best Oasis, GMS, Athenian -> Demolition/Scrap only.

    With `source` given, only that one is built (used by --source).
    """
    rows = []
    for src in (("best_oasis", "gms", "athenian") if source is None else (source,)):
        if src not in ("best_oasis", "gms", "athenian"):
            continue
        source = src
        disp = SOURCE_NAMES.get(source, source)
        root = MD / "hellenic" / "demolition" / source
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*.md")):
            raw = p.read_text(encoding="utf-8", errors="replace")
            d = parse_md_date(raw)
            if not d:
                continue
            # take the Market Commentary / Highlights body only
            body = re.split(r"\n## |\n# ", raw)
            text = " ".join(b.strip() for b in body if b.strip() and len(b.split()) >= 20)
            if not text:
                text = " ".join(raw.splitlines()[2:])
            t = clean_text(text[:3000])
            if len(t.split()) < 20:
                continue
            rows.append({
                "source": disp,
                "source_ref": f"{p.relative_to(MD).as_posix()}",
                "issue_date": d,
                "segment": "Demolition/Scrap",
                "text": t,
            })
    return rows


ALL_SOURCES = ["fearnleys", "baltic", "banchero_costa", "intermodal", "gibson",
               "affinity", "star_asia", "advanced_shipping", "xclusiv", "clarksons",
               "breakwave", "drewry", "poten", "signal", "best_oasis", "gms", "athenian",
               "fearnleys-md", "ssy", "lion"]


def build_all(args) -> list[dict]:
    rows = []
    rows += build_fearnleys_api()
    for src in ALL_SOURCES:
        if src == "fearnleys":
            # Fearnleys PDF adds the VLGC voice missing from the API
            rows += build_source("fearnleys")
        elif src in ("best_oasis", "gms", "athenian"):
            rows += build_demolition()
        else:
            rows += build_source(src)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=None)
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    if args.all or args.source is None:
        rows = build_all(args)
    else:
        src = args.source
        if src == "fearnleys_api":
            rows = build_fearnleys_api()
        elif src in ("best_oasis", "gms", "athenian"):
            rows = build_demolition()
        else:
            rows = build_source(src)

    df = pd.DataFrame(rows)
    if len(df):
        from scripts.sentiment.common import text_hash
        df["text_hash"] = df["text"].map(text_hash)
        df = df.drop_duplicates(subset=["source", "segment", "text_hash"])
    else:
        df["text_hash"] = pd.Series(dtype="object")
    df = df.sort_values(["issue_date", "source", "segment"]).reset_index(drop=True)

    out_pq = OUT / "units.parquet.gz"
    df.to_parquet(out_pq, compression="gzip", index=False)

    # jsonl.gz for humans / debugging
    out_json = OUT / "units.jsonl.gz"
    with __import__("gzip").open(out_json, "wt", encoding="utf-8") as fh:
        for _, r in df.iterrows():
            fh.write(json.dumps({k: r[k] for k in ("source", "issue_date", "segment", "text", "source_ref", "text_hash")}, ensure_ascii=False) + "\n")

    # report counts
    print(f"units total: {len(df)}")
    print("\nBy source x segment x year (top rows):")
    df["year"] = df["issue_date"].str[:4]
    table = df.groupby(["source", "segment", "year"]).size().reset_index(name="n")
    print(table.to_string(index=False))

    return 0


if __name__ == "__main__":
    sys.exit(main())
