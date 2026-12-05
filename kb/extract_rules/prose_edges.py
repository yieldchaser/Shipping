"""Sentence-level edge rules (S&P, time charter fixtures, newbuilding orders, demolition).

Each hook: hook(spec, doc, chunk, sid, text, linker) -> [(kind, record, new_entities)]
`kind` is always "state_facts"; records follow kb/extract_schema.StateFact. Every printed value is a
verbatim substring of `text`; entity ids come from the registry (Linker) or are declared `type:new:slug`
with the printed name present in `text` (the P5 gate re-checks both).
"""
from __future__ import annotations

import re

from .engine import slug

_PRICE = r"(?:(?:USD|US\$|US\s\$|\\?\$)\s?\d[\d,]*(?:\.\d+)?\s?(?:million|mill\.?|mn|m|k|bn)?\b|\d[\d,]*(?:\.\d+)?\s?(?:million|mill\.?|mn)\s?(?:USD|dollars)?)"
_RATE = r"(?:(?:USD|US\$|\\?\$)\s?\d[\d,]*(?:\.\d+)?\s?k?\s?(?:/day|/d\b|pd\b|p/d\b|per\s+day|pdpr)|\d[\d,]*(?:\.\d+)?\s?k?\s?(?:/day|pdpr|per\s+day))"
_GENERIC_BUYER = re.compile(r"^(?:undisclosed|unnamed|unknown|third\s+part|an?\s+undisclosed|buyers?$|the\s+buyers?|"
                            r"(?:greek|chinese|turkish|indian|korean|japanese|norwegian|german|singapore\w*|"
                            r"middle\s+eastern|european|far\s+eastern|asian|dutch|danish)\s+(?:buyers?|interests?|owners?|"
                            r"based\s+\w+)|\w+\s+interests?)", re.I)
_NAME = r"[A-Z][A-Za-z0-9&.'\-]*(?:\s+(?:[A-Z][A-Za-z0-9&.'\-]*|&|of|de|and|de|SA|AS|Ltd|Inc))*"
_SOLD_TO = re.compile(rf"\bsold\s+(?:en\s+bloc\s+)?to\s+(?:(?:the|an|a)\s+)?(?P<buyer>{_NAME}(?:\s+buyers?)?|undisclosed\s+buyers?|"
                      rf"unnamed\s+buyers?|a\s+third\s+party|third[- ]party\s+buyers?|(?:Greek|Chinese|Turkish|Indian|Korean|Japanese|Middle\s+Eastern|European|Singapore)\s+(?:buyers?|interests?))",
                      0)
_SOLD_PRICE = re.compile(rf"\b(?:for|at|price\s+of|priced\s+at|reported\s+at)\s+(?:about\s+|approximately\s+|around\s+)?(?P<p>{_PRICE})", re.I)
_TC = re.compile(rf"\b(?:fixed|chartered|time[- ]?chartered|fixing|booked|taken)\b[^.;]{{0,80}}?\b(?:to|by|with)\s+(?:(?:the|a|an)\s+)?(?P<ch>{_NAME})", 0)
_RATE_RE = re.compile(_RATE, re.I)
_PERIOD = re.compile(r"\b(?:for\s+)?(\d+(?:\.\d+)?\s*(?:-|to)?\s*\d*\s*(?:months?|years?|yrs?)|one\s+year|two\s+years?|three\s+years?|"
                     r"1\s?yr|12\s+months|trip|short\s+period|\d+\s*[-+]\s*\d+\s*months?)\b", re.I)
_ORDER = re.compile(rf"\b(?P<buyer>{_NAME})\s+(?:has\s+|have\s+)?(?:ordered|contracted|placed\s+an\s+order\s+for|signed\s+for)\s+"
                    rf"(?P<units>\d+\s+[A-Za-z0-9,\-\s]{{0,50}}?)\s+(?:at|with|from)\s+(?P<yard>{_NAME})", 0)
_DEMO = re.compile(r"\b(?:sold\s+for\s+(?:demolition|scrap(?:ping)?|recycling|breaking)|demolition\s+sale|scrapped|"
                   r"sold\s+to\s+(?:\w+\s+)?(?:breakers|recyclers|cash\s+buyers))\b", re.I)
_LDT = re.compile(r"(?:\$|USD|US\$)?\s?\d[\d,]*(?:\.\d+)?\s?(?:/ldt|per\s+ldt|usd/ldt|/lt)", re.I)
_LDT_QTY = re.compile(r"\d[\d,]*\s?ldt", re.I)
_DELIVERY = re.compile(r"\b(?:delivery|deliveries|delivered)\s+(?:in|by|from)?\s*((?:Q[1-4]\s+)?(?:19|20)\d{2}(?:\s*[-/]\s*(?:19|20)?\d{2})?)", re.I)
_DWT_RE = re.compile(r"\b\d{2,3}[,.]?\d{3}\s?dwt", re.I)


def _vessel_in(linker, text: str) -> str | None:
    if linker is None:
        return None
    ids = [e for e in linker.tag(text) if e.startswith("vessel:")]
    return ids[0] if ids else None


def _party(linker, span: str, new: dict) -> str | None:
    """Company id for a printed party name: registry id if linkable, else type:new:slug (name is in text)."""
    span = span.strip(" ,.;:*")
    if not span or len(span) < 3 or _GENERIC_BUYER.match(span):
        return None
    if linker is not None:
        ids = [e for e in linker.tag(span) if e.startswith("company:")]
        if ids:
            return ids[0]
    eid = f"company:new:{slug(span)}"
    new[eid] = span
    return eid


def sold_to(spec, doc, chunk, sid, text, linker):
    m = _SOLD_TO.search(text)
    if not m:
        return []
    vessel = _vessel_in(linker, text[: m.start()])
    if vessel is None:
        return []
    new: dict = {}
    dst = _party(linker, m.group("buyer"), new)
    if dst is None:
        eid = "company:new:undisclosed_buyer"
        new[eid] = m.group("buyer").strip()
        dst = eid
    attrs = []
    pm = _SOLD_PRICE.search(text, m.end())
    if pm:
        attrs.append({"key": "price", "value_as_printed": pm.group("p").strip()})
    return [("state_facts", {"type": "SOLD_TO", "src": vessel, "dst": dst, "attrs_printed": attrs,
                             "valid_from_printed": "", "valid_to_printed": ""}, new)]


def time_chartered(spec, doc, chunk, sid, text, linker):
    m = _TC.search(text)
    rm = _RATE_RE.search(text)
    if not m or not rm or _FIXTURE_LINE.search(text):
        return []
    vessel = _vessel_in(linker, text[: m.start() + 30])
    if vessel is None:
        return []
    new: dict = {}
    dst = _party(linker, m.group("ch"), new)
    if dst is None:
        return []
    attrs = [{"key": "rate_usd_day", "value_as_printed": rm.group(0).strip()}]
    pm = _PERIOD.search(text)
    if pm:
        attrs.append({"key": "period_months", "value_as_printed": pm.group(0).strip()})
    return [("state_facts", {"type": "TIME_CHARTERED_TO", "src": vessel, "dst": dst, "attrs_printed": attrs,
                             "valid_from_printed": "", "valid_to_printed": ""}, new)]


def ordered_at(spec, doc, chunk, sid, text, linker):
    m = _ORDER.search(text)
    if not m:
        return []
    new: dict = {}
    src = _party(linker, m.group("buyer"), new)
    dst = _party(linker, m.group("yard"), new)
    if not src or not dst:
        return []
    attrs = [{"key": "units", "value_as_printed": m.group("units").strip()}]
    pm = _SOLD_PRICE.search(text, m.end())
    if pm:
        attrs.append({"key": "price", "value_as_printed": pm.group("p").strip()})
    dm = _DELIVERY.search(text)
    if dm:
        attrs.append({"key": "delivery", "value_as_printed": dm.group(1).strip()})
    return [("state_facts", {"type": "ORDERED_AT", "src": src, "dst": dst, "attrs_printed": attrs,
                             "valid_from_printed": "", "valid_to_printed": ""}, new)]


def demolished_at(spec, doc, chunk, sid, text, linker):
    m = _DEMO.search(text)
    lm = _LDT.search(text)
    if not m or not lm:
        return []
    vessel = _vessel_in(linker, text)
    if vessel is None:
        return []
    ports = [e for e in linker.tag(text) if e.split(":")[0] in ("port", "country")] if linker else []
    if not ports:
        return []
    attrs = [{"key": "price_usd_ldt", "value_as_printed": lm.group(0).strip()}]
    qm = _LDT_QTY.search(text)
    if qm:
        attrs.append({"key": "ldt", "value_as_printed": qm.group(0).strip()})
    return [("state_facts", {"type": "DEMOLISHED_AT", "src": vessel, "dst": ports[0], "attrs_printed": attrs,
                             "valid_from_printed": "", "valid_to_printed": ""}, {})]


_FIXTURE_LINE = re.compile(
    r"(?P<v>[A-Z][A-Z0-9 .'\-]{2,30}?)\*{0,2},?\s*(?:blt|built)\s*(?:19|20)\d{2}[^\n]{0,90}?"
    r"[Ff]ixed\s+to\s+(?P<ch>[A-Z][A-Za-z0-9&.\-]*(?:\s[A-Z][A-Za-z0-9&.\-]*){0,2}?)\s+for\s+"
    r"(?P<per>\d+(?:\s?-\s?\d+)?\s*(?:months?|years?|yrs?))\s+at\s+(?P<rate>(?:USD|US\$|\\?\$)\s?\d[\d,]*(?:\.\d+)?)")


def fixture_lines(spec, doc, chunk, sid, text, linker):
    """'**NAME**, blt 2008, 6,661 teu, geared, Fixed to SEACON for 11-13 months at USD 115,000' lines."""
    out = []
    for m in _FIXTURE_LINE.finditer(text):
        name = m.group("v").strip(" *")
        new: dict = {}
        vessel = _vessel_in(linker, name)
        if vessel is None:
            vessel = f"vessel:new:{slug(name)}"
            new[vessel] = name
        dst = _party(linker, m.group("ch"), new)
        if dst is None:
            continue
        attrs = [{"key": "period_months", "value_as_printed": m.group("per").strip()},
                 {"key": "rate_usd_day", "value_as_printed": m.group("rate").strip()}]
        out.append(("state_facts", {"type": "TIME_CHARTERED_TO", "src": vessel, "dst": dst, "attrs_printed": attrs,
                                    "valid_from_printed": "", "valid_to_printed": ""}, new))
    return out


EDGE_HOOKS = [sold_to, time_chartered, ordered_at, demolished_at, fixture_lines]
