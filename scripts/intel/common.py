"""Shared constants and helpers for the Intelligence tab build (scripts/intel).

Everything the browser shows is normalised here: human labels, units,
ordinals, true minus signs. No internal ids, file names or snake_case keys
may leave this package (enforced by scripts/intel/qa_gate.py).
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
SITE = REPO / "data" / "kb_site"
SENT = REPO / "data" / "sentiment"
SCHEMA_VERSION = "intel_v1"

# --------------------------------------------------------------------------
# Segments
# --------------------------------------------------------------------------
# unit segment name (sentiment units) -> site key
UNIT_SEG = {
    "Capesize": "capesize", "Panamax": "panamax", "Supramax": "supramax",
    "Handysize": "handysize", "VLCC": "vlcc", "Suezmax": "suezmax",
    "Aframax": "aframax", "MR/LR1": "mr_clean", "LNG": "lng", "LPG": "vlgc",
    "Containers": "container", "S&P": "sp", "Demolition/Scrap": "demolition",
}
SEG_LABEL = {
    "capesize": "Capesize", "panamax": "Panamax", "supramax": "Supramax",
    "handysize": "Handysize", "vlcc": "VLCC", "suezmax": "Suezmax",
    "aframax": "Aframax", "mr_clean": "MR/LR", "lng": "LNG", "vlgc": "VLGC",
    "container": "Container", "sp": "S&P", "demolition": "Demolition",
    "dry_bulk": "Dry Bulk", "tanker": "Tankers", "gas": "Gas",
    "all_shipping": "All Shipping",
}
SECTORS = {
    "dry_bulk": ["capesize", "panamax", "supramax", "handysize"],
    "tanker": ["vlcc", "suezmax", "aframax", "mr_clean"],
    "gas": ["lng", "vlgc"],
    "container": ["container"],
}
SECTOR_OF = {s: k for k, v in SECTORS.items() for s in v}
SECTOR_OF.update({"sp": "specialty", "demolition": "specialty"})
FREIGHT_SEGS = [s for v in SECTORS.values() for s in v]
ALL_SEGS = FREIGHT_SEGS + ["sp", "demolition"]

# --------------------------------------------------------------------------
# Publishers: canonical names, tiers, segment baskets (spec section 6)
# --------------------------------------------------------------------------
CANON = {"Fearnleys PDF": "Fearnleys"}
TIER = {
    "Fearnleys": 1, "SSY": 1, "Gibson": 1, "Poten": 1, "Affinity": 1,
    "Intermodal": 1, "Banchero Costa": 1, "Clarksons": 1, "Seabrokers": 1,
    "Xclusiv": 1,
    "GMS": 2, "Best Oasis": 2, "Star Asia": 2, "Lion": 2, "Athenian": 2,
    "Advanced Shipping": 2, "Fearnleys Research": 2,
    "Baltic Exchange": 3, "Breakwave": 3, "Drewry": 3, "Signal": 3,
    "Hellenic Shipping News": 4,
}
TIER_LABEL = {1: "Chartering desk", 2: "Specialist desk", 3: "Research / index", 4: "Aggregator"}
_DRY = ["Fearnleys", "Fearnleys Research", "SSY", "Intermodal", "Banchero Costa", "Baltic Exchange", "Breakwave", "Xclusiv"]
_DIRTY = ["Gibson", "Poten", "Affinity", "Fearnleys", "Fearnleys Research", "Intermodal", "Banchero Costa", "Signal"]
_CLEAN = ["Gibson", "Poten", "Affinity", "Fearnleys", "Banchero Costa", "Signal"]
_GAS = ["Fearnleys", "Fearnleys Research", "Poten", "Gibson", "Affinity", "Clarksons"]
BASKET = {
    **{s: _DRY for s in SECTORS["dry_bulk"]},
    "vlcc": _DIRTY, "suezmax": _DIRTY, "aframax": _DIRTY, "mr_clean": _CLEAN,
    "lng": _GAS, "vlgc": _GAS,
    "container": ["Drewry", "Clarksons", "Fearnleys", "Intermodal", "Xclusiv"],
    "sp": ["Intermodal", "Xclusiv", "Banchero Costa", "Fearnleys", "Clarksons",
           "Advanced Shipping", "Seabrokers"],
    "demolition": ["GMS", "Best Oasis", "Star Asia", "Lion", "Athenian"],
}
ANCHOR = {
    **{s: "Fearnleys" for s in SECTORS["dry_bulk"]},
    "vlcc": "Gibson", "suezmax": "Gibson", "aframax": "Gibson", "mr_clean": "Gibson",
    "lng": "Fearnleys", "vlgc": "Fearnleys", "container": "Drewry",
    "sp": "Intermodal", "demolition": "GMS",
}

# --------------------------------------------------------------------------
# Cycle Score (spec 7.5)
# --------------------------------------------------------------------------
PILLAR_LABEL = {
    "rate_level": "Rate Level", "spot_momentum": "Spot Momentum",
    "term_structure": "Term Structure & Basis", "asset_values": "Asset Values",
    "supply": "Fleet Supply", "demand_flow": "Demand & Restocking",
    "positioning": "Positioning", "broker_sentiment": "Broker Sentiment",
}
HARD_WEIGHTS = {
    "rate_level": 0.15, "spot_momentum": 0.125, "term_structure": 0.125,
    "asset_values": 0.15, "supply": 0.15, "demand_flow": 0.125, "positioning": 0.075,
}
QUAL_WEIGHT = 0.10
ZONES = [  # (lower bound inclusive, name, action bias, colour token)
    (80, "Overheated", "Distribute / hedge", "coral"),
    (61, "Firm", "Hold, trail stops", "amber"),
    (40, "Neutral", "Hold / selective", "slate"),
    (21, "Soft", "Watch for a bottom", "softgreen"),
    (0, "Distress", "Accumulate", "teal"),
]


def zone_of(score):
    if score is None or (isinstance(score, float) and math.isnan(score)):
        return None
    for lo, name, bias, col in ZONES:
        if score >= lo:
            return {"name": name, "bias": bias, "color": col}
    return {"name": "Distress", "bias": "Accumulate", "color": "teal"}


# --------------------------------------------------------------------------
# Formatting helpers (spec 12.4)
# --------------------------------------------------------------------------
MINUS = "−"


def signed(x, nd=1):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "—"
    s = f"{abs(x):.{nd}f}"
    if round(x, nd) == 0:
        return f"{0:.{nd}f}"
    return ("+" if x > 0 else MINUS) + s


def ordinal(n: int) -> str:
    n = int(round(n))
    if 10 <= n % 100 <= 13:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def plural(n, word, plural_word=None):
    n = int(n)
    return f"{n:,} {word if n == 1 else (plural_word or word + 's')}"


def dmy(d) -> str:
    """'2026-12-04' -> '4 Dec 2026'."""
    if d is None:
        return "—"
    ts = pd.Timestamp(d)
    return f"{ts.day} {ts.strftime('%b %Y')}"


def week_range(friday) -> str:
    """Friday of the covered week -> '30 Nov–4 Dec 2026'."""
    f = pd.Timestamp(friday)
    m = f - pd.Timedelta(days=4)
    if m.month == f.month:
        return f"{m.day}–{f.day} {f.strftime('%b %Y')}"
    if m.year == f.year:
        return f"{m.day} {m.strftime('%b')}–{f.day} {f.strftime('%b %Y')}"
    return f"{dmy(m)}–{dmy(f)}"


def period_end(issue_date) -> pd.Timestamp:
    """Trading week a weekly report covers, as the Friday of that week.

    Reports dated Monday/Tuesday describe the previous trading week; reports
    dated Wednesday-Sunday describe the current one.
    """
    d = pd.Timestamp(issue_date).normalize()
    wd = d.weekday()  # Mon=0
    if wd <= 1:
        return d - pd.Timedelta(days=wd + 3)
    return d + pd.Timedelta(days=4 - wd) if wd <= 4 else d - pd.Timedelta(days=wd - 4)


def r(x, nd=2):
    if x is None:
        return None
    try:
        xf = float(x)
    except (TypeError, ValueError):
        return None
    if math.isnan(xf) or math.isinf(xf):
        return None
    return round(xf, nd)


def series_list(s: pd.Series, nd=2) -> list:
    return [r(v, nd) for v in s.tolist()]


def wilson(hits: int, n: int, z: float = 1.96):
    if n <= 0:
        return (None, None)
    p = hits / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, c - h), min(1.0, c + h))


def _finite(o):
    """NaN/inf -> None (JSON null), recursively; numpy scalars to plain Python."""
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_finite(v) for v in o]
    if hasattr(o, "item") and not isinstance(o, (str, bytes)):
        try:
            o = o.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(o, float) and not math.isfinite(o):
        return None
    return o


def write_json(name: str, obj, compact=True) -> Path:
    obj = _finite(obj)
    p = SITE / name
    p.parent.mkdir(parents=True, exist_ok=True)
    txt = json.dumps(obj, ensure_ascii=False, separators=(",", ":") if compact else None,
                     indent=None if compact else 1, allow_nan=False)
    # tmp + replace, with a short retry: on Windows a virus scanner briefly
    # holding the target made a 6-minute build die on EINVAL (2026-12-07).
    import os, time
    tmp = p.with_name(p.name + ".tmp")
    for attempt in range(5):
        try:
            tmp.write_text(txt, encoding="utf-8")
            os.replace(tmp, p)
            return p
        except OSError:
            if attempt == 4:
                raise
            time.sleep(0.5 * (attempt + 1))
    return p


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
