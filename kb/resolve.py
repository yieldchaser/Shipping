"""W2 entity resolver: map question names to entity_id via the `alias` table.

Task W2 fix 2: the P7 planner has to invent `entity_id`s for `graph`/`ppr`, so the multi-hop
arms are dead in practice (measured: c_multihop_entity 0/11 on the W2 subset). This module gives
the planner a real `resolve(name)` tool that queries `alias` (98k rows, normalised) and returns
candidate `entity_id`s, so a named vessel/company in the question can seed `graph`, `ppr`,
`events` and the transaction tape.

Strategy:
1. Extract the name phrase the question names: `The vessel X was reported ...` (X = vessel),
   `In <COMPANY> SEC 20F filed D` (COMPANY), or the first distinctive token run.
2. Match it exactly against `alias.alias_norm` / `entity.canonical_name` (normalised with
   p3_names.norm_text / norm_vessel_name).
3. Fall back to containment over the extracted name's tokens.

Never guesses: no match -> empty list, so the planner stays honest instead of fabricating an id.
"""
from __future__ import annotations

import re

import p3_names

# legal suffixes stripped before matching (they are not identity)
_SUFFIXES = frozenset("""INC INCORPORATED LTD LIMITED LLC PLC CORP CORPORATION CO COMPANY SA
NV BV AB ASA GMBH SE AG SRL PTE PT LP LLP HOLDINGS HOLDING GROUP THE""".split())
# words that never identify the subject
_STOP = frozenset("""the vessel was were reported sold fixed on charter at usd usd_m usd_per_day
usd_per_ldt which publications reported it and in how many documents list publication names what
when where who how many is are of on for with over under between a an per pct change after before
this that these those its their him her she he it mv mt ss ssy sec 20f 10k filed as give exact
number section item discusses about""".split())


def _strip_suffix(norm: str) -> str:
    toks = [t for t in norm.split() if t not in _SUFFIXES]
    return " ".join(toks)


def name_candidate(question: str) -> str | None:
    """The name phrase the question asks about, raw (pre-normalisation)."""
    q = question or ""
    m = re.search(r"\bThe vessel\s+([A-Za-z0-9][A-Za-z0-9\-' ]*?)\s+(?:was|is)\s+reported\b", q)
    if m:
        return m.group(1).strip().strip("'\"").strip()
    m = re.search(r"\bIn\s+([A-Za-z0-9][A-Za-z0-9\.\-&' ]*?)\s+SEC\b", q)
    if m:
        return m.group(1).strip().strip("'\"").strip()
    return None


def distinctive_tokens(question: str) -> list[str]:
    """Normalised non-stop tokens of the question, kept for fallback containment."""
    norm = p3_names.norm_text(question or "")
    out = []
    for t in norm.split():
        if t in _STOP or t in _SUFFIXES or len(t) < 3:
            continue
        if re.fullmatch(r"(19|20)\d\d(?:-\d\d(?:-\d\d)?)?", t):
            continue
        out.append(t)
    return out


def resolve_name(question: str, con, limit: int = 6) -> list[dict]:
    """Candidates for the entity named in `question`. Each: {entity_id, name, type, score}."""
    out: list[dict] = []
    seen: set[str] = set()

    def _push(eid, name, etype, score):
        if not eid or eid in seen:
            return
        seen.add(eid)
        out.append({"entity_id": eid, "name": name, "type": etype or "entity",
                    "score": round(float(score), 3)})

    def _alias_query(norm: str, want: int, qmin: int = 0) -> list:
        try:
            return con.execute(
                "SELECT a.alias_norm, a.entity_id, e.type, e.canonical_name, a.confidence"
                "  FROM alias a LEFT JOIN entity e ON e.entity_id = a.entity_id"
                " WHERE a.alias_norm = ? ORDER BY a.confidence DESC NULLS LAST LIMIT ?",
                [norm, want]).fetchall()
        except Exception:  # noqa: BLE001 - alias table absent on a partial DB
            return []

    # 1. exact phrase from question
    raw = name_candidate(question)
    if raw:
        norm = p3_names.norm_text(raw)
        norm_v = p3_names.norm_vessel_name(raw)
        for n in (norm, _strip_suffix(norm), norm_v):
            for an, eid, etype, cname, conf in _alias_query(n, limit):
                _push(eid, cname or an, etype, 100.0 + (conf or 0.0))
            if out:
                return out[:limit]
        # canonical_name
        try:
            rows = con.execute(
                "SELECT entity_id, type, canonical_name FROM entity"
                " WHERE canonical_name IN (?,?,?) LIMIT ?", [norm, _strip_suffix(norm), norm_v, limit]).fetchall()
        except Exception:  # noqa: BLE001
            rows = []
        for eid, etype, cname in rows:
            _push(eid, cname, etype, 95.0)
        if out:
            return out[:limit]
        # containment over the phrase's own tokens (phrase is shorter than the question, so
        # "REPORTED"/"SOLD" noise never enters)
        toks = [t for t in p3_names.norm_text(raw).split() if t not in _STOP and t not in _SUFFIXES
                and len(t) >= 3]
        if toks:
            parts = " AND ".join(["a.alias_norm LIKE ?"] * len(toks))
            try:
                rows = con.execute(
                    "SELECT a.alias_norm, a.entity_id, e.type, e.canonical_name, a.confidence"
                    "  FROM alias a LEFT JOIN entity e ON e.entity_id = a.entity_id"
                    f" WHERE {parts} ORDER BY a.confidence DESC NULLS LAST LIMIT ?",
                    [*[f"%{t}%" for t in toks], limit]).fetchall()
            except Exception:  # noqa: BLE001
                rows = []
            for an, eid, etype, cname, conf in rows:
                _push(eid, cname or an, etype, 80.0 + (conf or 0.0))
            if out:
                return out[:limit]

    # 2. fallback: distinctive tokens over the whole question, longest first (vessel names usually
    #    the longest run), entity-type preference vessel/company over index/country/route.
    type_rank = {"vessel": 0, "company": 1, "port": 2, "person": 3, "index": 4, "route": 5,
                 "country": 6, "commodity": 7}
    for tok in sorted(distinctive_tokens(question), key=len, reverse=True):
        if len(tok) < 3:
            continue
        try:
            rows = con.execute(
                "SELECT a.alias_norm, a.entity_id, e.type, e.canonical_name, a.confidence"
                "  FROM alias a LEFT JOIN entity e ON e.entity_id = a.entity_id"
                " WHERE a.alias_norm LIKE ? AND e.type IN ('vessel','company')"
                " ORDER BY a.confidence DESC NULLS LAST LIMIT ?",
                [f"%{tok}%", limit]).fetchall()
        except Exception:  # noqa: BLE001
            continue
        for an, eid, etype, cname, conf in rows:
            _push(eid, cname or an, etype, 30.0 + len(tok) - 10 * type_rank.get(etype or "", 5))
        if out:
            break
    out.sort(key=lambda r: -r["score"])
    return out[:limit]
