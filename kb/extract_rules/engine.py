"""W16 deterministic extraction engine (no LLM): markdown tables -> observations, prose -> claims/events/edges.

Design
  * Input is what `kb/ingest_weekly.py` already has per document: the document row and its chunk rows
    (chunk_id, ord, kind, body, sentence offsets, heading path). Nothing else is read.
  * Output rows have the same shapes the LLM path feeds to `p5_build.build_rows` (gated-row dicts with
    `kept = {state_facts, events, claims}`), plus `observations` shaped like the `observation` table.
  * Anti-fabrication (absolute): every number in an output row is the printed string cut from the chunk
    body. `verify_*` assert that each printed number occurs verbatim in the source text and that the
    numeric value is the deterministic parse of the printed string. Nothing is estimated, scaled to a
    different unit, filled or interpolated. A failed assertion raises `FabricationError`.
  * Every row carries `extractor = "rules:<name>@<version>"`.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable

ENGINE_VERSION = "1.0"


class FabricationError(AssertionError):
    """A number in an output row is not verbatim in the source text."""


# --------------------------------------------------------------------------- numbers
_CUR = r"(?:US\$|USD|US\s?\$|\$|EUR|€|GBP|£|CNY|RMB|¥)"
_NUM_US = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+"
_NUM_EU = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?|,\d+"
_SUFFIX = r"(?:%|pts?|bps|[kK]|[mM]n?|bn|[bB]|x)"
_SIGN = "[+\\-−–]"
_CELL_RE = {
    "us": re.compile(rf"^\(?\s*({_SIGN}?)\s*({_CUR})?\s*({_SIGN}?)\s*({_NUM_US})\s*({_SUFFIX})?\s*\)?$"),
    "eu": re.compile(rf"^\(?\s*({_SIGN}?)\s*({_CUR})?\s*({_SIGN}?)\s*({_NUM_EU})\s*({_SUFFIX})?\s*\)?$"),
}
_MD_STRIP = re.compile(r"[*_`]+")
_NBSP = re.compile(r"[   ]")
_UNIT_OF = {"%": "pct", "k": "k", "m": "m", "mn": "m", "bn": "bn", "b": "bn", "x": "x", "pt": "points",
            "pts": "points", "bps": "bps"}
_CUR_UNIT = {"$": "usd", "us$": "usd", "usd": "usd", "€": "eur", "eur": "eur", "£": "gbp", "gbp": "gbp",
             "cny": "cny", "rmb": "cny", "¥": "cny"}


def clean_cell(raw: str) -> str:
    s = _NBSP.sub(" ", raw or "")
    s = _MD_STRIP.sub("", s)
    return s.strip()


def parse_number(cell: str, conv: str = "us") -> dict | None:
    """Parse one cell that is *only* a number (optional currency / sign / % / k m bn suffix).

    Returns {printed, value, unit} or None. `printed` is the cell text as printed (markdown emphasis
    stripped); `value` is the deterministic parse under the number convention (`us`: 1,234.5;
    `eu`: 1.234,5). Percent values are NOT divided by 100 (the printed number is the value).
    """
    s = clean_cell(cell)
    if not s or len(s) > 60:
        return None
    rx = _CELL_RE["eu" if conv == "eu" else "us"]
    m = rx.match(s) if len(s) <= 24 else None
    if not m:
        # "WoW: +0.28%", "+0.2% (320k)", "12.5*": the leading number token is the printed value
        w = _WRAPPED_RE.match(s)
        if not w:
            return None
        s = w.group("n").strip()
        m = rx.match(s)
        if not m:
            return None
    sign1, cur, sign2, num, suf = m.groups()
    digits = num
    if conv == "eu":
        digits = digits.replace(".", "").replace(",", ".")
    else:
        digits = digits.replace(",", "")
    try:
        val = float(digits)
    except ValueError:
        return None
    neg = (sign1 or sign2) in ("-", "−", "–") or (s.startswith("(") and s.endswith(")"))
    if neg:
        val = -val
    unit = None
    if cur:
        unit = _CUR_UNIT.get(re.sub(r"\s", "", cur).lower())
    if suf:
        unit = (unit + "_" if unit else "") + _UNIT_OF.get(suf.lower(), suf.lower())
    return {"printed": s, "value": val, "unit": unit}


_WRAPPED_RE = re.compile(
    rf"^(?:[A-Za-z][A-Za-z ./\-]{{0,14}}:\s*)?(?P<n>{_SIGN}?\s?(?:{_CUR}\s?)?{_SIGN}?(?:\d[\d.,]*|\.\d+)\s?(?:%|[kKmM]|bn)?)"
    r"\s*[?†‡]?\s*(?:\*+|\([^)]*\)|\[[^\]]*\])?\s*$")
_PAIR_RE = re.compile(r"(?P<lab>[A-Za-z][A-Za-z0-9 ]{0,11}|(?:19|20)\d{2}):\s*(?P<num>[+\-]?\$?\d[\d.,]*%?)(?=\s*(?:/|;|,|$))")
_PAREN_NUM = re.compile(r"\(\s*(\d[\d,.]*)\s*\)\s*$")
YEAR_ONLY_RE = re.compile(r"^(?:19|20)\d{2}$")


# --------------------------------------------------------------------------- dates
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MONTH_NAMES = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
                r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_D_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_D_NUM = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2}|\d{4})$")
_D_DMY_TXT = re.compile(rf"^(\d{{1,2}})(?:st|nd|rd|th)?[\s\-/]+{_MONTH_NAMES}\.?,?(?:[\s\-/]+(\d{{2}}|\d{{4}}))?$", re.I)
_D_MDY_TXT = re.compile(rf"^{_MONTH_NAMES}\.?[\s\-/]+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?[\s\-/]+(\d{{2}}|\d{{4}}))?$", re.I)
_D_MY_DASH = re.compile(rf"^{_MONTH_NAMES}-(\d{{2}})$", re.I)
_D_MY_TXT = re.compile(rf"^{_MONTH_NAMES}\.?[\s\-/']+(\d{{2}}|\d{{4}})$", re.I)


def _year(y: str) -> int:
    n = int(y)
    return n + 2000 if n < 100 else n


def parse_date(text: str, ref: dt.date, dayfirst: bool = True) -> tuple[dt.date, dt.date] | None:
    """Printed date cell -> (from, to). Month-year cells span the month. A printed day/month without a
    year takes the document's own publication year (the printed day and month are kept)."""
    s = clean_cell(text)
    if not s or len(s) > 24:
        return None
    try:
        m = _D_ISO.match(s)
        if m:
            d = dt.date(int(m[1]), int(m[2]), int(m[3]))
            return d, d
        m = _D_NUM.match(s)
        if m:
            a, b, y = int(m[1]), int(m[2]), _year(m[3])
            day, mon = (a, b) if (dayfirst or a > 12) else (b, a)
            d = dt.date(y, mon, day)
            return d, d
        m = _D_DMY_TXT.match(s)
        if m:
            y = _year(m[3]) if m[3] else ref.year
            d = dt.date(y, MONTHS[m[2][:3].lower()], int(m[1]))
            return d, d
        m = _D_MY_DASH.match(s)
        if m and int(m[2]) in {ref.year % 100 - 1, ref.year % 100, ref.year % 100 + 1}:
            y = _year(m[2])
            mon = MONTHS[m[1][:3].lower()]
            first = dt.date(y, mon, 1)
            nxt = dt.date(y + (mon == 12), mon % 12 + 1, 1)
            return first, nxt - dt.timedelta(days=1)
        m = _D_MDY_TXT.match(s)
        if m:
            y = _year(m[3]) if m[3] else ref.year
            d = dt.date(y, MONTHS[m[1][:3].lower()], int(m[2]))
            return d, d
        m = _D_MY_TXT.match(s)
        if m:
            y = _year(m[2])
            mon = MONTHS[m[1][:3].lower()]
            first = dt.date(y, mon, 1)
            nxt = dt.date(y + (mon == 12), mon % 12 + 1, 1)
            return first, nxt - dt.timedelta(days=1)
    except ValueError:
        return None
    return None


def to_date(v) -> dt.date | None:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- spec
@dataclass
class Spec:
    """Per-publisher configuration of the generic engine."""
    name: str
    version: str = "1.0"
    num_conv: str = "us"                 # "us" | "eu" | "auto" (read the convention line in the report)
    dayfirst: bool = True
    max_header_rows: int = 3
    skip_table: Callable[[list[list[str]]], bool] | None = None
    eu_row_re: str | None = None         # rows whose label matches use the EU number convention (1.234 = 1234)
    row_date_col: bool = True            # a date-like label cell dates the row
    heading_in_series: bool = True
    prose_hooks: list[Callable] = field(default_factory=list)
    prose_obs: bool = True               # 'US$372/t', '$25,000 per day' printed in sentences -> observations
    kv_obs: bool = True                  # 'Label: value' bullet lines in prose -> observations
    claims: bool = True
    events: bool = True
    edges: bool = True
    min_sentence_chars: int = 40
    max_sentence_chars: int = 700

    @property
    def extractor(self) -> str:
        return f"rules:{self.name}@{self.version}"


# --------------------------------------------------------------------------- tables
_SEP_ROW = re.compile(r"^\s*\|?[\s:|\-]+\|?\s*$")
_CONV_RE = re.compile(r"number\s+convention\*{0,2}\s*:?\s*\*{0,2}\s*(EU|US)\b", re.I)


def detect_conv(spec: Spec, chunks: list[dict]) -> str:
    if spec.num_conv != "auto":
        return spec.num_conv
    for ch in chunks:
        m = _CONV_RE.search(ch.get("body") or "")
        if m:
            return m.group(1).lower()
    return "us"


def split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def parse_table(body: str) -> list[tuple[int, list[str]]]:
    """[(line_no, cells)] for the data lines of one markdown table chunk (separator rows dropped)."""
    out = []
    for i, line in enumerate((body or "").split("\n")):
        if "|" not in line or _SEP_ROW.match(line):
            continue
        out.append((i, split_row(line)))
    return out


def _is_year_header(cells: list[str], conv: str) -> bool:
    nums = [c for c in cells if parse_number(c, conv)]
    return bool(nums) and all(YEAR_ONLY_RE.match(clean_cell(c)) for c in nums)


def table_observations(spec: Spec, doc: dict, chunk: dict, conv: str, stats: Counter) -> list[dict]:
    body = chunk.get("body") or ""
    rows = parse_table(body)
    if len(rows) < 2:
        return []
    width = max(len(c) for _, c in rows)
    grid = [(ln, c + [""] * (width - len(c))) for ln, c in rows]
    if spec.skip_table and spec.skip_table([c for _, c in grid]):
        stats["tables_skipped"] += 1
        return []
    ref = to_date(doc["published_at"]) or dt.date(1970, 1, 1)
    # header rows: leading rows without numeric cells (year-only cells count as header text)
    nh = 0
    for _, cells in grid[: spec.max_header_rows]:
        nnum = sum(1 for c in cells if parse_number(c, conv) and not YEAR_ONLY_RE.match(clean_cell(c)))
        if nnum == 0 or _is_year_header(cells, conv):
            nh += 1
        else:
            break
    headers, data = grid[:nh], grid[nh:]
    if not data:
        return []
    # label columns = leading columns with < 50% numeric data cells
    nlab = 0
    for j in range(width):
        col = [c[j] for _, c in data if clean_cell(c[j])]
        if not col:
            nlab = j + 1
            continue
        frac = sum(1 for c in col if parse_number(c, conv)) / len(col)
        if frac >= 0.5:
            break
        nlab = j + 1
    nlab = min(nlab, width - 1) if width > 1 else 0
    col_head: list[str] = []
    col_dates: list[tuple[dt.date, dt.date] | None] = []
    for j in range(width):
        parts: list[str] = []
        pd = None
        for _, h in headers:
            t = clean_cell(h[j])
            if t and (not parts or parts[-1] != t):
                parts.append(t)
            if t and pd is None:
                pd = parse_date(t, ref, spec.dayfirst)
        col_head.append(" / ".join(parts))
        col_dates.append(pd)
    hp = chunk.get("heading_path") or ""
    heading = (" > ".join(hp) if isinstance(hp, (list, tuple)) else str(hp)) if spec.heading_in_series else ""
    subhead = ""
    out: list[dict] = []
    for ln, cells in data:
        labels = [clean_cell(c) for c in cells[:nlab] if clean_cell(c)]
        rconv = "eu" if (spec.eu_row_re and any(re.search(spec.eu_row_re, l, re.I) for l in labels)) else conv
        numeric = [(j, parse_number(cells[j], rconv)) for j in range(nlab, width)]
        numeric = [(j, p) for j, p in numeric if p]
        if not numeric:
            nonempty = [clean_cell(c) for c in cells if clean_cell(c)]
            if len(nonempty) == 1:
                subhead = nonempty[0]
            continue
        row_period = None
        if spec.row_date_col:
            for lab in labels:
                row_period = parse_date(lab, ref, spec.dayfirst)
                if row_period:
                    break
        label = " | ".join(dict.fromkeys(
            l for l in labels if not (row_period and parse_date(l, ref, spec.dayfirst))))
        pairs = []
        for j in range(nlab, width):
            if parse_number(cells[j], conv):
                continue
            found = [(m.group("lab").strip(), parse_number(m.group("num"), conv)) for m in _PAIR_RE.finditer(clean_cell(cells[j]))]
            found = [(lab, q) for lab, q in found if q]
            if len(found) >= 2:
                pairs += [(j, q, " " + lab) for lab, q in found]
        extra = []
        for j in range(nlab, width):
            pm = _PAREN_NUM.search(clean_cell(cells[j]))
            if pm and parse_number(cells[j], conv):
                q = parse_number(pm.group(1), conv)
                if q and not q["unit"]:
                    extra.append((j, q, " (parenthetical)"))
        suffix_of = {id(q): suf for _, q, suf in pairs}
        for j, p in numeric + [(j, q) for j, q, _ in extra] + [(j, q) for j, q, _ in pairs]:
            is_extra = any(j == e[0] and p is e[1] for e in extra)
            period = col_dates[j] or row_period or (ref, ref)
            ent = " | ".join(x for x in (heading, subhead, label) if x)
            meas = (col_head[j] or f"col{j}") + (" (parenthetical)" if is_extra else "") + suffix_of.get(id(p), "")
            out.append({
                "series_key": f"{spec.name}::{meas} | {ent}",
                "measurement": meas, "entity": ent, "row_label": label, "heading": heading,
                "period_from": period[0], "period_to": period[1],
                "value": p["value"], "unit": p["unit"], "raw_cell": p["printed"],
                "doc_id": doc["doc_id"], "chunk_id": chunk["chunk_id"], "table_ord": int(chunk.get("ord") or 0),
                "row_ord": ln, "col_ord": j, "published_at": ref,
                "method": spec.extractor, "provenance": "reported_table", "conv": rconv,
            })
    return out


_KV_RE = re.compile(r"^\s*(?:[-*•]\s*)?(?:\*\*)?(?P<label>[^:|\n]{3,90}?)(?::\*\*|\*\*:|:)\s*(?P<rest>[^\n]{1,140})$")
_KV_NUM = re.compile(
    rf"(?<![\w.,])(?P<n>{_SIGN}?\s?(?:{_CUR}\s?)?{_SIGN}?(?:\d{{1,3}}(?:[,.]\d{{3}})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?|[.,]\d+)\s?(?:%|[kK]|[mM]n?|bn)?)(?![\w])")


def kv_observations(spec: Spec, doc: dict, chunk: dict, conv: str) -> list[dict]:
    """`- Label: 59.59 (%)` / `latest 2026 week 43: 9.008 (mdwt)` lines -> one observation per line."""
    ref = to_date(doc["published_at"]) or dt.date(1970, 1, 1)
    out = []
    hp = chunk.get("heading_path") or ""
    heading = " > ".join(hp) if isinstance(hp, (list, tuple)) else str(hp)
    for ln, line in enumerate((chunk.get("body") or "").split("\n")):
        m = _KV_RE.match(line)
        if not m or "|" in line:
            continue
        label = clean_cell(m.group("label"))
        if not re.search(r"[A-Za-z]{3}", label):
            continue
        rest = m.group("rest")
        nm = _KV_NUM.search(clean_cell(rest))
        if not nm:
            continue
        p = parse_number(nm.group("n"), conv)
        if not p or YEAR_ONLY_RE.match(p["printed"]):
            continue
        out.append({
            "series_key": f"{spec.name}::value | {heading} | {label}", "measurement": "value",
            "entity": f"{heading} | {label}", "row_label": label, "heading": heading,
            "period_from": ref, "period_to": ref, "value": p["value"], "unit": p["unit"],
            "raw_cell": p["printed"], "doc_id": doc["doc_id"], "chunk_id": chunk["chunk_id"],
            "table_ord": int(chunk.get("ord") or 0), "row_ord": ln, "col_ord": 0, "published_at": ref,
            "method": spec.extractor, "provenance": "reported_prose", "conv": conv})
    return out



_PV_RE = re.compile(
    r"(?P<n>(?:US\$|USD|\x5c?\$)\s?\d[\d,]*(?:\.\d+)?(?:\s?[kK]\b|\s?(?:million|mn|m)\b)?)"
    r"(?:\s?[-–]\s?(?P<n2>\d[\d,]*(?:\.\d+)?))?\s?"
    r"(?P<u>/\s?(?:t|ton|tonne|mt|day|ldt|lt|d|dmt)\b|\s?per\s+(?:day|ton|tonne|ldt)\b|\s?pd\b|\s?p/d\b)", re.I)


def prose_value_observations(spec: Spec, doc: dict, chunk: dict, conv: str) -> list[dict]:
    """Currency-per-unit prices printed in sentences ("US$372/t", "$25,000 per day") -> observations."""
    ref = to_date(doc["published_at"]) or dt.date(1970, 1, 1)
    body = chunk.get("body") or ""
    hp = chunk.get("heading_path") or ""
    heading = " > ".join(hp) if isinstance(hp, (list, tuple)) else str(hp)
    out = []
    for m in _PV_RE.finditer(body):
        p = parse_number(m.group("n").replace(chr(92), ""), conv)
        if not p:
            continue
        before = re.findall(r"[A-Za-z][A-Za-z\-]+", body[max(0, m.start() - 70): m.start()])[-4:]
        label = " ".join(before)
        unit = re.sub(r"\s|per", "", m.group("u")).strip("/") or "unit"
        cands = [(p, "")]
        if m.group("n2"):
            p2 = parse_number(m.group("n2"), conv)
            if p2:
                p2["unit"] = p["unit"]
                cands = [(p, "_low"), (p2, "_high")]
        for q, side in cands:
            out.append({
                "series_key": f"{spec.name}::price_per_{unit}{side} | {heading} | {label}",
                "measurement": f"price_per_{unit}{side}",
                "entity": f"{heading} | {label}", "row_label": label, "heading": heading,
                "period_from": ref, "period_to": ref, "value": q["value"], "unit": q["unit"],
                "raw_cell": q["printed"], "doc_id": doc["doc_id"], "chunk_id": chunk["chunk_id"],
                "table_ord": int(chunk.get("ord") or 0), "row_ord": m.start(), "col_ord": 1 if not side else 2,
                "published_at": ref, "method": spec.extractor, "provenance": "reported_prose", "conv": conv})
    return out



def verify_observation(o: dict, body: str) -> None:
    """Anti-fabrication: printed cell occurs verbatim in the chunk and value == parse(printed)."""
    raw = o["raw_cell"]
    if raw not in body and raw not in _MD_STRIP.sub("", body):
        raise FabricationError(f"printed cell {raw!r} not in source chunk")
    p = parse_number(raw, o.get("conv") or "us")
    if p is None or p["value"] != o["value"]:
        raise FabricationError(f"value {o['value']!r} is not the parse of printed {raw!r}")


# --------------------------------------------------------------------------- prose
_UP = (r"rose|rises?|rising|gained?|gains|climbed|climbs?|increased?|increases|firmed|firmer|firming|firms|"
       r"higher|improved|improving|strengthened|strengthening|jumped|surged?|advanced|rallied|rally|lifted|"
       r"uptick|rebounded|recovered|recovering|stronger|tighter|bullish|upward|hikes?|raised")
_DOWN = (r"fell|falls?|falling|dropped|drops?|declined?|declining|lower|softer|softened|softening|weaker|"
         r"weakened|weakening|eased|easing|eases|slipped|slid|lost|dipped|retreated|decreased?|sank|plunged|"
         r"slumped|under\s+pressure|bearish|downward|cuts?|slower|dampened|shed")
_FLAT = r"unchanged|steady|stable|flat|sideways|little\s+changed|static|rangebound|range-bound"
UP_RE = re.compile(rf"\b(?:{_UP})\b", re.I)
DOWN_RE = re.compile(rf"\b(?:{_DOWN})\b", re.I)
FLAT_RE = re.compile(rf"\b(?:{_FLAT})\b", re.I)
FORECAST_RE = re.compile(
    r"\b(expect(?:s|ed|ing)?|anticipat\w+|forecast\w*|should|will|likely|outlook|project\w+|"
    r"next\s+(?:week|month|quarter|year)|coming\s+(?:weeks?|months?)|going\s+forward|could|may|"
    r"poised|set\s+to|prospects?|we\s+(?:see|think|believe))\b", re.I)
CAUSAL_RE = re.compile(
    r"\b(because|due\s+to|driven\s+by|as\s+a\s+result|amid|on\s+the\s+back\s+of|thanks\s+to|owing\s+to|"
    r"caused|led\s+to|supported\s+by|weighed\s+on|pressured\s+by|underpinned|on\s+account\s+of|"
    r"resulting\s+in|fuelled|fueled|boosted\s+by|in\s+response\s+to|triggered)\b", re.I)
HORIZON_RE = re.compile(
    r"\b(next\s+(?:few\s+)?(?:days?|weeks?|months?|quarters?|years?)|coming\s+(?:days?|weeks?|months?)|"
    r"(?:in\s+)?the\s+(?:near|short|medium|long)\s+(?:term|run)|short[- ]term|medium[- ]term|long[- ]term|"
    r"Q[1-4]\s*(?:20)?\d{2}|H[12]\s*(?:20)?\d{2}|(?:first|second)\s+half(?:\s+of)?(?:\s+20\d{2})?|"
    r"20[2-3]\d|this\s+(?:week|month|quarter|year)|week\s+\d{1,2})\b", re.I)
DOMAIN_RE = re.compile(
    r"\b(rates?|freight|demand|supply|tonnage|fixtures?|market|charter\w*|vessels?|fleet|index|indices|"
    r"capesize|panamax|supramax|ultramax|handysize|handymax|vlcc|suezmax|aframax|mr|lr[12]?|lng|lpg|"
    r"bunker\w*|newbuild\w*|second-?hand|scrap|demolition|ore|coal|grain|steel|bauxite|alumina|port|"
    r"congestion|ffa|forward|spot|time[- ]?charter|tc|dwt|teu|container|tanker|bulk\w*|iron|copper|"
    r"aluminium|aluminum|nickel|zinc|lithium|cobalt|oil|crude|gas)\b", re.I)
_UNITS = (r"%|k\b|m\b|mn\b|bn\b|million\b|billion\b|points?\b|pts\b|/day\b|/t(?:onne)?\b|/mt\b|per\s+day\b|"
          r"pd\b|dwt\b|teu\b|ldt\b|cbm\b")
VALUE_RE = re.compile(rf"(?:{_CUR}\s?)?\d[\d,]*(?:\.\d+)?(?:\s?(?:{_UNITS}))?", re.I)
WHEN_RE = re.compile(
    rf"\b(?:(?:this|last|next)\s+(?:week|month|quarter|year)|yesterday|today|tomorrow|"
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH_NAMES}(?:\s+\d{{4}})?|{_MONTH_NAMES}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?|"
    rf"Q[1-4]\s*(?:20)?\d{{2}}|{_MONTH_NAMES}\s+\d{{4}}|week\s+\d{{1,2}})\b", re.I)

EVENT_TYPES = [
    ("canal_disruption", re.compile(r"\b(suez|panama\s+canal|red\s+sea|bosphorus|hormuz|houthi|canal\s+(?:transit|closure|disruption)|rerout\w+)\b", re.I)),
    ("port_congestion", re.compile(r"\b(congest\w+|queue\w*|port\s+delays?|waiting\s+times?|anchorage\s+delays?)\b", re.I)),
    ("strike_labour", re.compile(r"\b(strikes?|industrial\s+action|walk-?outs?|labou?r\s+(?:dispute|unrest|shortage))\b", re.I)),
    ("sanction_policy", re.compile(r"\b(sanction\w*|embargo\w*|price\s+cap|blacklist\w*|shadow\s+fleet|OFAC|general\s+license)\b", re.I)),
    ("trade_policy", re.compile(r"\b(tariffs?|import\s+dut(?:y|ies)|export\s+(?:ban|tax|dut(?:y|ies)|quota)|trade\s+(?:war|deal|talks|policy)|USTR|port\s+fees?)\b", re.I)),
    ("regulation", re.compile(r"\b(IMO|CII|EEXI|EU\s+ETS|FuelEU|regulat\w+|MARPOL|carbon\s+(?:tax|levy))\b", re.I)),
    ("weather", re.compile(r"\b(typhoon|hurricane|cyclone|monsoon|storm|flood\w*|fog|heavy\s+rain|drought|low\s+water|weather)\b", re.I)),
    ("accident_casualty", re.compile(r"\b(collision|grounding|grounded|explosion|casualty|casualties|fire\s+on\s+board|oil\s+spill|hijack\w*)\b", re.I)),
    ("newbuilding_wave", re.compile(r"\b(newbuilding\s+orders?|orderbook|order\s+book)\b", re.I)),
    ("demolition_wave", re.compile(r"\b(demolition\s+(?:volume|activity|sales))\b", re.I)),
    ("production_guidance", re.compile(r"\b(production\s+(?:guidance|target|cut|increase|outlook)|mine\s+output|quarterly\s+production)\b", re.I)),
    ("company_guidance", re.compile(r"\b(guidance|dividend|buyback|net\s+(?:income|profit|loss)|EBITDA)\b", re.I)),
]
_SENT_NOISE = re.compile(r"^(?:\W*|source:|page\s+\d+|disclaimer)", re.I)


def sentence_texts(chunk: dict) -> list[tuple[int, str]]:
    body = chunk.get("body") or ""
    out = []
    for sid, a, b in chunk.get("sentences") or []:
        t = (body[a:b] or "").strip()
        if t:
            out.append((int(sid), t))
    return out


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:48]


def direction_of(text: str) -> str:
    up, dn, fl = bool(UP_RE.search(text)), bool(DOWN_RE.search(text)), bool(FLAT_RE.search(text))
    if up and dn:
        return "mixed"
    if up:
        return "up"
    if dn:
        return "down"
    if fl:
        return "flat"
    return "na"


def printed_value(text: str) -> str:
    """First number-with-unit phrase of the sentence, verbatim; '' if none carries a unit/currency."""
    for m in VALUE_RE.finditer(text):
        s = m.group(0).strip()
        if not re.search(r"\d", s):
            continue
        if re.fullmatch(r"\d[\d,]*(?:\.\d+)?", s):
            continue          # bare number without a unit or currency: not a magnitude by itself
        return s
    return ""


def prose_rows(spec: Spec, doc: dict, chunk: dict, linker, stats: Counter) -> dict:
    """Claims / events / edges (as `kept` records) for one prose chunk, cited by sentence id."""
    kept = {"state_facts": [], "events": [], "claims": []}
    new_entities: dict[str, str] = {}
    cid = chunk["chunk_id"]
    for sid, text in sentence_texts(chunk):
        if not (spec.min_sentence_chars <= len(text) <= spec.max_sentence_chars):
            continue
        if _SENT_NOISE.match(text) and len(text) < 60:
            continue
        if spec.edges:
            for hook in spec.prose_hooks:
                for kind, rec, new in hook(spec, doc, chunk, sid, text, linker) or []:
                    rec.update({"chunk": cid, "sids": [sid]})
                    rec.setdefault("confidence", 0.7)
                    kept[kind].append(rec)
                    new_entities.update(new or {})
                    stats[f"hook_{kind}"] += 1
        dirn = direction_of(text)
        domain = bool(DOMAIN_RE.search(text))
        if not domain:
            continue
        subjects = linker.tag(text) if (linker is not None and (dirn != "na" or FORECAST_RE.search(text))) else []
        fc, cs = bool(FORECAST_RE.search(text)), bool(CAUSAL_RE.search(text))
        if spec.claims and (dirn != "na" or fc) and (subjects or fc or cs):
            kind = "forecast" if fc else ("causal" if cs else "view")
            hz = HORIZON_RE.search(text)
            kept["claims"].append({
                "kind": kind, "subjects": subjects[:4], "direction": dirn,
                "horizon_printed": hz.group(0) if (hz and kind == "forecast") else "",
                "chunk": cid, "sids": [sid], "confidence": 0.6})
            stats["claims"] += 1
        if spec.events:
            etype = None
            for name, rx in EVENT_TYPES:
                if rx.search(text):
                    etype = name
                    break
            mag = printed_value(text)
            if etype is None and dirn in ("up", "down", "mixed") and mag:
                etype = "market_move"
            if etype is not None:
                when = WHEN_RE.search(text)
                kept["events"].append({
                    "type": etype, "summary": text[:300],
                    "roles": [{"role": "subject", "entity": e} for e in (subjects or [])[:3]],
                    "when_printed": when.group(0) if when else "", "magnitude_printed": mag,
                    "chunk": cid, "sids": [sid], "confidence": 0.6})
                stats["events"] += 1
    return {"kept": kept, "new_entities": new_entities}


def verify_prose(kept: dict, quote_by_sid: dict[int, str]) -> None:
    """Every printed number of every record must occur verbatim in the sentence it cites."""
    for kind, recs in kept.items():
        for rec in recs:
            quote = " ".join(quote_by_sid.get(s, "") for s in rec["sids"])
            vals: list[str] = []
            if kind == "state_facts":
                vals = [a["value_as_printed"] for a in rec.get("attrs_printed", [])]
                vals += [rec.get("valid_from_printed") or "", rec.get("valid_to_printed") or ""]
            elif kind == "events":
                vals = [rec.get("when_printed") or "", rec.get("magnitude_printed") or ""]
            else:
                vals = [rec.get("horizon_printed") or ""]
            for v in vals:
                if v and v not in quote:
                    raise FabricationError(f"{kind} printed value {v!r} not verbatim in cited sentence")
            if kind == "events" and rec.get("summary") and rec["summary"] not in quote:
                raise FabricationError("event summary is not a verbatim slice of the cited sentence")


# --------------------------------------------------------------------------- driver
def series_id_for(key: str) -> str:
    return "s:" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def run(spec: Spec, doc: dict, chunks: list[dict], linker=None, strict: bool = True) -> dict:
    """Extract one document. Returns {observations, gated, stats, extractor}."""
    stats: Counter = Counter()
    conv = detect_conv(spec, chunks)
    observations: list[dict] = []
    gated: list[dict] = []
    published = to_date(doc["published_at"])
    for ch in chunks:
        body = ch.get("body") or ""
        try:
            if ch.get("kind") == "table":
                obs = table_observations(spec, doc, ch, conv, stats)
                for o in obs:
                    verify_observation(o, body)
                    o["series_id"] = series_id_for(o["series_key"])
                observations.extend(obs)
                stats["table_chunks"] += 1
                stats["observations"] += len(obs)
            elif ch.get("kind") == "prose":
                if spec.kv_obs:
                    obs = kv_observations(spec, doc, ch, conv)
                    for o in obs:
                        verify_observation(o, body)
                        o["series_id"] = series_id_for(o["series_key"])
                    observations.extend(obs)
                    stats["observations"] += len(obs)
                if spec.prose_obs:
                    pobs = prose_value_observations(spec, doc, ch, conv)
                    for o in pobs:
                        verify_observation(o, body)
                        o["series_id"] = series_id_for(o["series_key"])
                    observations.extend(pobs)
                    stats["observations"] += len(pobs)
                if not ch.get("extract", True):
                    continue
                res = prose_rows(spec, doc, ch, linker, stats)
                kept = res["kept"]
                if not any(kept.values()):
                    continue
                verify_prose(kept, dict(sentence_texts(ch)))
                for recs in kept.values():
                    for r in recs:
                        r["extractor"] = spec.extractor
                gated.append({
                    "chunk_id": ch["chunk_id"], "doc_id": doc["doc_id"], "published_at": published,
                    "kept": kept, "new_entities": res["new_entities"], "_pass": spec.extractor})
                stats["prose_chunks"] += 1
        except FabricationError:
            if strict:
                raise
            stats["fabrication_dropped"] += 1
    return {"observations": observations, "gated": gated, "stats": dict(stats), "extractor": spec.extractor}
