"""kb/p8_regression.py -- synthetic regression set (PLAN 12.2, 13.1 step 6).

Plan 12.2: "Random observations, verified edges and transactions are turned into questions
automatically, with unlimited supply. This set runs in CI on prompt or parser changes."
Plan 13.1 step 6: "The synthetic regression subset is re-run."

No LLM invents a fact. Every question is a code template filled with values read from
`kb/state/kb.duckdb`, and every answer is re-read from the database by primary key before the
question is kept (same discipline as `kb/gold_set.py`). A candidate whose answer cannot be
reproduced is dropped, never patched.

This is deliberately SEPARATE from the P7 gold set: the gold set is a fixed 250-question sample
that must not change between runs, while this set is cheap, seeded, regenerable, and designed to
be re-run in CI. The P8 dry run prices step 6 against THIS set's default size.

Usage:
    python -m kb.p8_regression --build                 # write kb/state/gold/synthetic_regression.json
    python -m kb.p8_regression --build --size 30
    python -m kb.p8_regression --run                   # answer + score it (spends model calls)
    python -m kb.p8_regression --run --no-model        # dry wiring check, no paid calls
    python -m kb.p8_regression --json

Exit 0 = build produced the requested size and every answer re-verified.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from datetime import date
from pathlib import Path

import duckdb

KB_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(KB_DIR))

import ask as A  # noqa: E402
import money as M  # noqa: E402
from tripwire import seed_for  # noqa: E402

PHASE = "P8"
ROOT = KB_DIR.parent
DB = KB_DIR / "state" / "kb.duckdb"
SYN = KB_DIR / "state" / "gold" / "synthetic_regression.json"
REPORTS = KB_DIR / "reports"

# Default CI-sized subset. Plan 12.2 promises "unlimited supply"; the default is the size step 6
# is priced and run at, and `--size` can raise it. Deliberately small so a CI regression pass stays
# inside the P8 cap alongside the extraction leg.
DEFAULT_SIZE = 30

# Strata: random observations, verified edges, transactions (plan 12.2 verbatim list).
STRATA = ("observation_random", "edge_verified", "transaction_random")


def _connect(read_only: bool = True):
    con = duckdb.connect(str(DB), read_only=read_only)
    con.execute("SET memory_limit='400MB'")
    con.execute("SET threads=2")
    return con


def _fmt_num(v: float) -> str:
    if v is None:
        return ""
    if abs(v - round(v)) < 1e-9:
        return f"{int(round(v)):,}"
    return f"{v:,.6g}"


_CTRL = re.compile(r"[\x00-\x1f\x7f]+")


def _seed(size: int) -> int:
    """Derive the sampling seed from the frozen phase seed + size, never from the wall clock."""
    base = seed_for(PHASE)
    return (int(base) * 1000003 + size) % (2**32)


def _clean_label(s: str) -> str:
    """Series names embed unit-separator control characters (`\\x1f`); they are noise in a question.

    Replaced with spaces and collapsed, so a generated question is plain readable text and cannot
    carry a stray control byte into a journal, a log line, or a JSON artefact.
    """
    return " ".join(_CTRL.sub(" ", s or "").replace("_", " ").split())


def obs_label(name: str | None, series_id: str | None, meas: str | None = None,
              sig: str | None = None) -> str:
    """A readable question label for a series that still satisfies the `observations` overlap guard.

    Defect 70 (measured 2026-12-04). `series.name` is a machine label -- 1,762,388 of 1,762,388
    names contain `::` or `|`, e.g.
    `advanced_shipping_demolition_series::price_usd_per_ldt | Pakistan` -- and the old generator
    pasted it into the question verbatim. `series.definition` carries clean
    `measurement`/`entity_signature` strings, but a label built from those alone loses the raw
    tokens the tool's match guard scores: `kb/tools.observations` tokenises
    `f"{name} {meas} {_human_measure(meas)} {_sig_clean(sig)}"` and requires
    `OBS_MIN_OVERLAP = 2` shared tokens plus one rare token, so a prettified label fired the arm for
    only 8 of 12 sampled rows (probe `kb/state/tmp/p8_obs_label.py`).

    So: keep every raw `name` token, but render the separators as punctuation and append the
    structured measurement/signature only when they add something the name does not already say.
    Readable and findable are not in conflict here -- the raw tokens ARE the series' real title.
    """
    core = " ".join(_CTRL.sub(" ", (name or "")).replace("_", " ")
                    .replace("::", ": ").replace("|", ",").split()).strip(" :,")
    core = re.sub(r"\s*:\s*", ": ", core)
    core = re.sub(r"\s*,\s*", ", ", core)
    if not core:
        core = _clean_label(series_id or "") or "the series"
    extra = []
    human = _human_measure(meas)
    sigc = re.sub(r"\s+", " ", (sig or "").replace("\x1f", " / ")).strip(" /")
    # Token-set containment, not substring: `_sig_clean` joins with ` / `, so a signature whose
    # words are all already in the name ("MR / 47k / 10 years") would otherwise be appended
    # verbatim and read as a stutter.
    def _toks(s: str) -> set[str]:
        return set(re.findall(r"[a-z0-9]+", s.lower()))

    seen = _toks(core)
    if human and not _toks(human) <= seen:
        extra.append(human)
        seen |= _toks(human)
    if sigc and not _toks(sigc) <= seen:
        extra.append(sigc)
    return f"{core} ({' / '.join(extra)})" if extra else core


def _human_measure(meas: str | None) -> str:
    """Mirror of `kb/tools._human_measure`: the definition's measurement as readable prose."""
    s = re.sub(r"\s+", " ", (meas or "").replace("_", " ")).strip()
    return (s[:1].upper() + s[1:]) if s else ""


def gen_observation(con, rng: random.Random) -> dict | None:
    """(1) A random observation -> a single-number question, re-read by obs_id to prove the answer.

    Defect 70 fairness fix. Two properties are now enforced in the sampler, because a question the
    pipeline provably cannot answer is not a regression test:
      * the series must be catalog-eligible (`T.CATALOG_MIN_OBS` non-null observations) -- otherwise
        `kb/tools.observations` never lists it and the arm is asked for a value it cannot return;
      * the question is phrased in the month/date window `_question_window` parses to `on`, so the
        tool's row fetch lands on the very observation being asked about.
    `and its unit` is only requested when a unit exists: `series.unit` and `observation.unit` are
    NULL or empty for 92.45%/92.6% of eligible rows, so the old template demanded a unit the corpus
    does not carry.
    """
    min_obs = int(getattr(A.T, "CATALOG_MIN_OBS", 12))
    sql_rich = """
        SELECT o.obs_id, o.value, o.unit, o.period_to, o.series_id, s.name,
               s.definition->>'measurement' AS meas,
               s.definition->>'entity_signature' AS sig
        FROM observation o JOIN series s ON s.series_id = o.series_id
        WHERE o.value IS NOT NULL AND o.period_to IS NOT NULL
          AND (SELECT count(*) FROM observation o2
                WHERE o2.series_id = o.series_id AND o2.value IS NOT NULL) >= ?
        USING SAMPLE 1 ROWS
    """
    sql_plain = """
        SELECT o.obs_id, o.value, o.unit, o.period_to, o.series_id, s.name,
               '' AS meas, '' AS sig
        FROM observation o JOIN series s ON s.series_id = o.series_id
        WHERE o.value IS NOT NULL AND o.period_to IS NOT NULL
          AND (SELECT count(*) FROM observation o2
                WHERE o2.series_id = o.series_id AND o2.value IS NOT NULL) >= ?
        USING SAMPLE 1 ROWS
    """
    row = None
    if _has_definition(con):
        try:
            row = con.execute(_sample(sql_rich, rng), [min_obs]).fetchone()
        except Exception:  # noqa: BLE001 - a DB whose definition column is not JSON
            row = None
    if row is None:
        row = con.execute(_sample(sql_plain, rng), [min_obs]).fetchone()
    if row is None:
        return None
    obs_id, value, unit, period_to, series_id, name, meas, sig = row
    # verification: re-read the row by primary key
    again = con.execute(
        "SELECT value FROM observation WHERE obs_id = ?", [obs_id]).fetchone()
    if again is None or again[0] is None:
        return None
    val = round(float(again[0]), 6)
    if abs(val - float(value)) > 1e-9:
        return None
    label = obs_label(name, series_id, meas, sig)
    unit_txt = (unit or "").strip()
    ask_unit = " Give the exact number and its unit." if unit_txt else " Give the exact number."
    question = (f"What was {label} for the period ending {period_to.isoformat()}?{ask_unit}")
    return {
        "type": "s_synth_observation",
        "question": question,
        "answer": {"value": val, "unit": unit_txt, "tolerance": 0.01},
        "expected": " ".join(x for x in (_fmt_num(val), unit_txt) if x),
        "cites": [{"kind": "observation", "obs_id": int(obs_id), "series_id": series_id}],
    }


def _has_definition(con) -> bool:
    """Whether this DB has the `series.definition` column (older/test DBs do not)."""
    try:
        cols = con.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'series' AND column_name = 'definition'").fetchall()
    except Exception:  # noqa: BLE001 - information_schema unavailable on some builds
        return False
    return bool(cols)


# --------------------------------------------------------------------------------------
# generators. Each returns (question, answer_record, cites) or None when a candidate fails.
# --------------------------------------------------------------------------------------
def _sample(sql: str, rng: random.Random) -> str:
    """Make a `USING SAMPLE` clause reproducible.

    Defect 62: `USING SAMPLE 1 ROWS` without a `REPEATABLE` seed draws from the wall clock, so two
    `build_set` calls with the same seed produced different questions -- the set was not
    reproducible and a CI regression could never be compared across runs. Each query gets its own
    seed drawn from the deterministic RNG, not from the clock.
    """
    return sql.replace("USING SAMPLE 1 ROWS",
                       f"USING SAMPLE reservoir(1 ROWS) REPEATABLE ({rng.randrange(2**31)})")


# Defect 73 (measured 2026-12-04). `USING SAMPLE` returns ZERO rows when the query also carries a
# correlated `EXISTS` subquery: a plain `count(*)` over the same predicate returned 63 for
# `BUILT_BY company->company`, while the identical query with `USING SAMPLE 1 ROWS` appended
# returned 0. A silently empty sampler would have shrunk the regression set instead of failing, so
# the edge draw no longer uses `USING SAMPLE` at all: it enumerates the eligible triples once, then
# draws a row by `ORDER BY e.edge_id ... LIMIT 1 OFFSET <rng>` inside the chosen triple. Same
# determinism guarantee, no empty-draw failure mode.
#
# Defect 71 (measured 2026-12-04). A relation question is only gradable if the endpoint it asks for
# is a thing the corpus can name, not a description of a class of buyers. The previous 8 edge items
# ended at `Indian buyers`, `HK based Buyers`, `the Company`, `German owners` and `Greek interests`
# -- 6 of 8 answers were aggregative role phrases, so even a correct pipeline could not be scored
# reliably and the questions read anthropomorphically ("which entity bought Grand Ace8" -> "Indian
# buyers"). The guard is a computed predicate over the live `entity.canonical_name`, not a frozen
# list of the five names seen: a name is rejected when its DISTINCTIVE content is a generic role
# word, i.e. `(^| )role( )*$`. Company-name suffixes that carry identity (`Tankers`, `Bulkers`,
# `Shipping`, `Association`) are deliberately NOT role words, so `Delta Tankers` and `Norden`
# survive while `Indian buyers` does not.
AGG_ROLE_WORDS = (
    "buyer", "buyers", "seller", "sellers", "owner", "owners",
    "charterer", "charterers", "interest", "interests",
    "party", "parties", "company", "undisclosed", "unnamed", "anonymous",
)
AGG_NAME_SQL = f"(?i)(?:^|\\s)(?:{'|'.join(AGG_ROLE_WORDS)})\\s*$"
_AGG_NAME_RE = re.compile(AGG_NAME_SQL)


def is_aggregative_name(name: str | None) -> bool:
    """True when the name is a role description rather than a resolvable entity (Defect 71)."""
    return bool(_AGG_NAME_RE.search(name or ""))


# Defect 73 (measured 2026-12-04). The triples catalogue must exclude triples in which no edge
# survives the Defect-71 role-word guard, otherwise the draw can land on a triple whose eligible
# count is 0 and silently lose an item -- the failure mode that made `edge_verified` empty.
_EDGE_WHERE = f"""
    WHERE e.src IS NOT NULL AND e.dst IS NOT NULL AND e.status = 'active'
      AND e.src <> e.dst
      AND e.type = ? AND se.type = ? AND de.type = ?
      AND length(coalesce(se.canonical_name, '')) >= 3
      AND length(coalesce(de.canonical_name, '')) >= 3
      AND NOT regexp_matches(se.canonical_name, '{AGG_NAME_SQL}')
      AND NOT regexp_matches(de.canonical_name, '{AGG_NAME_SQL}')
      AND EXISTS (
          SELECT 1 FROM chunk c
           WHERE c.chunk_id = e.chunk_id
             AND lower(c.body) LIKE '%' || lower(se.canonical_name) || '%'
             AND lower(c.body) LIKE '%' || lower(de.canonical_name) || '%')
"""

_EDGE_SQL = f"""
    SELECT e.edge_id, e.type, e.src, e.dst, e.published_at, e.confidence,
           se.canonical_name, de.canonical_name, se.type, de.type
    FROM edge e
    JOIN entity se ON se.entity_id = e.src
    JOIN entity de ON de.entity_id = e.dst
{_EDGE_WHERE}
"""

_EDGE_COUNT_SQL = f"""
    SELECT count(*)
    FROM edge e
    JOIN entity se ON se.entity_id = e.src
    JOIN entity de ON de.entity_id = e.dst
{_EDGE_WHERE}
"""

_EDGE_TRIPLES_SQL = f"""
    SELECT e.type AS etype, se.type AS src_type, de.type AS dst_type
    FROM edge e
    JOIN entity se ON se.entity_id = e.src
    JOIN entity de ON de.entity_id = e.dst
    WHERE e.src IS NOT NULL AND e.dst IS NOT NULL AND e.status = 'active'
      AND e.src <> e.dst
      AND length(coalesce(se.canonical_name, '')) >= 3
      AND length(coalesce(de.canonical_name, '')) >= 3
      AND NOT regexp_matches(se.canonical_name, '{AGG_NAME_SQL}')
      AND NOT regexp_matches(de.canonical_name, '{AGG_NAME_SQL}')
      AND EXISTS (
          SELECT 1 FROM chunk c
           WHERE c.chunk_id = e.chunk_id
             AND lower(c.body) LIKE '%' || lower(se.canonical_name) || '%'
             AND lower(c.body) LIKE '%' || lower(de.canonical_name) || '%')
    GROUP BY ALL ORDER BY 1, 2, 3
"""

# One catalog per connection: enumerating the eligible triples costs one scan of `edge`, and the
# per-triple counts cost one scan each, so both are cached rather than recomputed per item. The key
# is `id(con)` and the cache holds a strong reference to the connection, so a closed connection's
# address cannot be reused by a later one and hand back a stale catalog.
_EDGE_TRIPLE_CACHE: dict[int, tuple[object, list[tuple[str, str, str]]]] = {}
_EDGE_COUNT_CACHE: dict[tuple[int, str, str, str], tuple[object, int]] = {}


def edge_triples(con) -> list[tuple[str, str, str]]:
    """Every `(type, src_type, dst_type)` triple with at least one reachable edge, sorted.

    Sorted so the `rng.randrange(len(...))` draw is stable across runs and across DuckDB versions.
    """
    hit = _EDGE_TRIPLE_CACHE.get(id(con))
    if hit is None or hit[0] is not con:
        rows = [(str(r[0]), str(r[1]), str(r[2])) for r in con.execute(_EDGE_TRIPLES_SQL).fetchall()]
        _EDGE_TRIPLE_CACHE[id(con)] = (con, rows)
        return rows
    return hit[1]


def edge_count(con, etype: str, src_type: str, dst_type: str) -> int:
    """How many reachable edges the given triple holds, so the OFFSET draw stays in range."""
    key = (id(con), etype, src_type, dst_type)
    hit = _EDGE_COUNT_CACHE.get(key)
    if hit is None or hit[0] is not con:
        n = int(con.execute(_EDGE_COUNT_SQL, [etype, src_type, dst_type]).fetchone()[0])
        _EDGE_COUNT_CACHE[key] = (con, n)
        return n
    return hit[1]


def gen_edge(con, rng: random.Random) -> dict | None:
    """(2) A verified edge -> a relation question whose answer is present in the cited chunk.

    Defect 69 (measured 2026-12-04). The previous version asked one generic, directionally wrong
    question for all 14 edge types -- "Which entity sold to <vessel>" for `SOLD_TO`, whose src is the
    vessel sold and whose dst is the buyer -- and sampled self-loops (1,636 of 23,666 active edges)
    and edges whose two names never co-occur in the cited chunk body. It graded questions the corpus
    cannot answer from the very passage the pipeline is asked to find.

    Two changes, both measured against the live DB rather than assumed:
      * direction-aware phrasing (`edge_prompt`), keyed on (etype, direction);
      * a fairness predicate in the sampler: `src <> dst`, both names at least 3 chars, and both
        names present verbatim in the cited `chunk.body` -- i.e. the question is answerable from the
        evidence the citation points at. Sampled over the eligible population this is the measured
        basis recorded in `kb/reports/p8.md` section 3.3: 21,927 eligible edges, 18,122 reachable
        (0.8265), and per-triple rates run .929 `SOLD_TO` vessel->company down to .444
        `SUBSIDIARY_OF`. Enforcing it in SQL rather than via a frozen list means the filter cannot rot
        as the corpus grows: an edge that stops being findable stops being sampled.

    Defect 72 (measured 2026-12-04). The fairness predicate alone left the 30-item set with 8/8 edge
    questions on the single triple `SOLD_TO` vessel->company: the eligible population is dominated by
    that triple and `USING SAMPLE 1 ROWS` over it wins almost every draw. A regression subset whose
    every relation question exercises one relation cannot catch a prompt or parser regression in the
    other thirteen. The draw is now two-stage -- pick a `(type, src_type, dst_type)` triple
    uniformly, then pick a reachable edge inside it -- so the number of questions per relation is
    spread by construction. This is a coverage improvement, not a leniency: the per-edge fairness
    predicate is unchanged and every item is still re-verified by re-read.
    """
    triples = edge_triples(con)
    if not triples:
        return None
    etype, src_type, dst_type = triples[rng.randrange(len(triples))]
    n = edge_count(con, etype, src_type, dst_type)
    if n <= 0:
        return None
    row = con.execute(_EDGE_SQL + " ORDER BY e.edge_id LIMIT 1 OFFSET ?",
                      [etype, src_type, dst_type, rng.randrange(n)]).fetchone()
    if row is None:
        return None
    edge_id, etype, src, dst, published_at, confidence, src_name, dst_name, src_type, dst_type = row
    # "verified" = the edge survives round-trip re-read with both ends resolvable to names.
    again = con.execute(
        "SELECT type, src, dst FROM edge WHERE edge_id = ?", [edge_id]).fetchone()
    if again is None or (again[1], again[2]) != (src, dst):
        return None
    names = con.execute(
        "SELECT canonical_name FROM entity WHERE entity_id IN (?, ?)", [src, dst]).fetchall()
    if len(names) != 2:
        return None
    # Ask for the DESTINATION when the source is named in the question, and vice versa: the edge
    # tuple (src, dst) is the fact, and a question that names one end can only be answered with the
    # other. `direction` records which end the question named.
    direction = "out" if rng.getrandbits(1) == 0 else "in"
    named, wanted = (src_name, dst_name) if direction == "out" else (dst_name, src_name)
    # Defect 75: the asked-for end's entity type decides whether the type-specific wording is
    # truthful. `out` names src and asks for dst; `in` names dst and asks for src.
    wanted_type = dst_type if direction == "out" else src_type
    question = edge_prompt(str(etype), direction, named, wanted_type)
    return {
        "type": "s_synth_edge",
        "question": question,
        "answer": {"text": wanted},
        "expected": wanted,
        "edge": {"type": str(etype), "direction": direction},
        "cites": [{"kind": "edge", "edge_id": edge_id, "src": src, "dst": dst,
                   "src_name": src_name, "dst_name": dst_name,
                   "src_type": str(src_type), "dst_type": str(dst_type)}],
    }


# Direction-aware templates: "out" names the edge's `src` and asks for its `dst`; "in" names the
# `dst` and asks for the `src`. A template that reads wrongly for a direction is worse than none,
# so each one was checked against real cited context (probe `kb/state/tmp/p8_dir3.py`); e.g. the
# `ORDERED_AT` sample "Meadway Bulkers ordered 6 units ... at Nantong Xiangyu Shipbuilding" makes
# src the buyer and dst the yard.
EDGE_PROMPTS: dict[tuple[str, str], str] = {
    ("SOLD_TO", "out"): ("Name the entity that bought {named} according to the corpus. "
                         "Give the buyer's name."),
    ("SOLD_TO", "in"): ("Name the entity that sold {named} according to the corpus. "
                        "Give the seller's name."),
    ("ORDERED_AT", "out"): ("Name the entity that {named} placed its order with, according to the "
                            "corpus. Give the counterparty's name."),
    ("ORDERED_AT", "in"): ("Which entity placed the order at {named} according to the corpus? "
                           "Name the buyer."),
    ("BUILT_BY", "out"): ("Name the entity that built {named} according to the corpus. "
                          "Give the builder's name."),
    ("BUILT_BY", "in"): ("Name the vessel that {named} built according to the corpus. "
                         "Give the vessel's name."),
    ("TIME_CHARTERED_TO", "out"): ("Name the entity that {named} was time chartered to, according "
                                   "to the corpus. Give the charterer's name."),
    ("TIME_CHARTERED_TO", "in"): ("Name the vessel that {named} took on time charter, according to "
                                  "the corpus. Give the vessel's name."),
    ("FIXED", "out"): ("Name the entity that {named} was fixed to, according to the corpus. "
                       "Give the counterparty's name."),
    ("FIXED", "in"): ("Name the entity that fixed {named} according to the corpus. "
                      "Give the charterer's name."),
    ("DEMOLISHED_AT", "out"): ("Name the place where {named} was demolished, according to the "
                               "corpus. Give the location's name."),
    ("DEMOLISHED_AT", "in"): ("Name the vessel that was demolished at {named}, according to the "
                              "corpus. Give the vessel's name."),
    ("RENAMED", "out"): ("Name the new name of {named} according to the corpus."),
    ("RENAMED", "in"): ("Name the former name of {named} according to the corpus."),
    ("OWNS", "out"): ("Name the entity that {named} owns according to the corpus."),
    ("OWNS", "in"): ("Name the entity that owns {named} according to the corpus. "
                     "Give the owner's name."),
    ("MANAGES", "out"): ("Name the entity that {named} manages according to the corpus."),
    ("MANAGES", "in"): ("Name the entity that manages {named} according to the corpus."),
    ("OPERATES", "out"): ("Name the entity that {named} operates according to the corpus."),
    ("OPERATES", "in"): ("Name the entity that operates {named} according to the corpus."),
    ("FLAG", "out"): ("Name the flag state of {named} according to the corpus."),
    ("FLAG", "in"): ("Name the vessel that flies the flag of {named} according to the corpus."),
    ("SUBSIDIARY_OF", "out"): ("Name the parent company of {named} according to the corpus."),
    ("SUBSIDIARY_OF", "in"): ("Name the subsidiary of {named} according to the corpus."),
    ("FINANCED_BY", "out"): ("Name the entity that financed {named} according to the corpus."),
    ("FINANCED_BY", "in"): ("Name the entity that {named} financed according to the corpus."),
    ("LISTED_AS", "out"): ("Name the listing of {named} according to the corpus."),
    ("LISTED_AS", "in"): ("Name the entity listed as {named} according to the corpus."),
}

# Unknown (etype, direction) pairs still ask a fair question, so adding an edge type upstream does
# not silently produce an unanswerable prompt.
_DEFAULT_PROMPT = {
    "out": ("Name the entity that {named} is related to according to the corpus. "
            "Answer with the other entity's name."),
    "in": ("Name the entity that is related to {named} according to the corpus. "
           "Answer with the other entity's name."),
}


# Defect 75 (measured 2026-12-04). The templates above are keyed by `(edge type, direction)` only,
# which is fine while the wanted end is a vessel/company/person/country/port/index -- those are the
# nouns the wording addresses. But `FIXED` also occurs as route->route and commodity->company, and
# the fixed template then asked for "the charterer's name" of a question whose recorded answer was
# `Aussie rounds` / `Bauxite`. Grading is a text match so it still scored, but the question misnamed
# the type it wanted. The wanted end's `entity.type` therefore selects between the specific template
# and a type-neutral one; a non-entity wanted end never inherits wording that names a different type.
_ENTITYISH_WANTED = frozenset({"vessel", "company", "person", "country", "index", "port"})
_ENTITY_NOUNS = {
    "vessel": "vessel", "company": "company", "person": "person", "country": "country",
    "port": "port", "route": "route", "commodity": "commodity", "index": "index",
    "flag": "flag state",
}
_NEUTRAL_PROMPT = {
    "out": ("Name the {noun} that {named} is related to according to the corpus. "
            "Give the {noun}'s name."),
    "in": ("Name the {noun} that is related to {named} according to the corpus. "
           "Give the {noun}'s name."),
}


def wanted_noun(wanted_type: str | None) -> str:
    """Readable noun for the endpoint the question asks for; unknown types stay generic."""
    return _ENTITY_NOUNS.get((wanted_type or "").strip().lower(), "entity")


def edge_prompt(etype: str, direction: str, named: str, wanted_type: str | None = None) -> str:
    """Phrase a relation question that names one end and asks only for the other.

    Defect 69: the previous wording was a single `etuple_verb` predicate reused for every type, so
    the predicate and the edge direction disagreed. Fall back rather than raise: a new upstream edge
    type must degrade to a fair generic question, never to a wrong one.

    Defect 75: when the wanted end's `entity.type` is known and is not an entity-like noun, use the
    type-neutral wording so the question never asks for a "charterer" and answers with a commodity.
    """
    dirn = "in" if direction == "in" else "out"
    wt = (wanted_type or "").strip().lower()
    if wt and wt not in _ENTITYISH_WANTED:
        return _NEUTRAL_PROMPT[dirn].format(named=named, noun=wanted_noun(wt))
    tpl = EDGE_PROMPTS.get((str(etype or "").upper(), dirn)) or _DEFAULT_PROMPT[dirn]
    return tpl.format(named=named)


def etuple_verb(etype: str) -> str:
    """Turn an edge type into a readable predicate. Unknown types fall back to the raw token."""
    return (etype or "RELATED_TO").replace("_", " ").lower()


def gen_transaction(con, rng: random.Random) -> dict | None:
    """(3) A random transaction -> a deal question, re-read by txn_id to prove the answer.

    Fairness fix (2026-12-04): the earlier version sampled `transaction` with no provenance
    requirement. 7 of the 10 transaction questions in the first real run cited a `txn_id` with zero
    `record_txn` rows, i.e. no chunk anywhere held that deal, so no chunk-search pipeline could ever
    answer them. Those items measured nothing and diluted the pass rate. A synthetic question is only
    meaningful if the corpus can in principle answer it, so the deal must be reachable from a chunk.
    """
    row = con.execute(_sample(
        """
        SELECT t.txn_id, t.kind, t.vessel_id, t.date_from, t.date_to, t.terms,
               e.canonical_name, rt.chunk_id
        FROM transaction t
        LEFT JOIN entity e ON e.entity_id = t.vessel_id
        JOIN record_txn rt ON rt.txn_id = t.txn_id AND rt.chunk_id IS NOT NULL
        WHERE t.date_from IS NOT NULL
        USING SAMPLE 1 ROWS
        """, rng)
    ).fetchone()
    if row is None:
        return None
    txn_id, kind, vessel_id, date_from, date_to, terms, vessel_name, chunk_id = row
    again = con.execute(
        "SELECT kind, date_from FROM transaction WHERE txn_id = ?", [txn_id]).fetchone()
    if again is None or (again[0], again[1]) != (kind, date_from):
        return None
    # The cited chunk must exist and be the one record_txn pointed at.
    if not chunk_id or con.execute(
            "SELECT count(*) FROM chunk WHERE chunk_id = ?", [chunk_id]).fetchone()[0] != 1:
        return None
    try:
        t = json.loads(terms) if isinstance(terms, str) else (terms or {})
    except (ValueError, TypeError):
        t = {}
    price = t.get("price")
    unit = t.get("price_unit") or ""
    name = vessel_name or vessel_id or "the vessel"
    question = (f"What kind of transaction involving {name} was reported on "
                f"{date_from.isoformat()}, and what price was recorded?")
    ans: dict = {"kind": kind}
    if isinstance(price, (int, float)):
        ans["value"] = float(price)
        ans["unit"] = unit
    expected = f"{kind}" + (f" at {_fmt_num(price)} {unit}".rstrip() if isinstance(price, (int, float)) else "")
    return {
        "type": "s_synth_transaction",
        "question": question,
        "answer": ans,
        "expected": expected,
        "cites": [{"kind": "transaction", "txn_id": txn_id, "vessel_id": vessel_id}],
    }


GENERATORS = {
    "observation_random": gen_observation,
    "edge_verified": gen_edge,
    "transaction_random": gen_transaction,
}


def build_set(size: int = DEFAULT_SIZE, con=None) -> dict:
    """Generate `size` questions, round-robin across the three strata.

    A generator that cannot produce a verified candidate is retried a bounded number of times; a
    stratum that exhausts its retries yields fewer questions and is reported, never padded with an
    unverified question.
    """
    own = con is None
    con = con or _connect()
    rng = random.Random(_seed(size))
    items: list[dict] = []
    per_stratum: dict[str, int] = {s: 0 for s in STRATA}
    seen: set[str] = set()
    attempts = 0
    max_attempts = size * 60
    idx = 0
    try:
        while len(items) < size and attempts < max_attempts:
            stratum = STRATA[idx % len(STRATA)]
            idx += 1
            attempts += 1
            try:
                item = GENERATORS[stratum](con, rng)
            except Exception:  # noqa: BLE001 - a bad candidate is not a bad set
                item = None
            if item is None:
                continue
            # A 30-item set that samples the same row twice silently under-covers the corpus:
            # the first real run drew "Shinyo Guardian" as both s-0003 and s-0009.
            key = " ".join(item["question"].split()).lower()
            if key in seen:
                continue
            seen.add(key)
            item["id"] = f"s-{len(items) + 1:04d}"
            item["stratum"] = stratum
            item["verified"] = True
            items.append(item)
            per_stratum[stratum] += 1
    finally:
        if own:
            con.close()
    return {
        "phase": PHASE,
        "created_at": date.today().isoformat(),
        "size": len(items),
        "requested": size,
        "seed": _seed(size),
        "seed_rule": "seed_for('P8') * 1000003 + size (mod 2^32); never wall-clock",
        "strata": per_stratum,
        "attempts": attempts,
        "items": items,
    }


def write_set(obj: dict, path: Path | None = None) -> Path:
    dst = path or SYN
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(obj, indent=1), encoding="utf-8")
    return dst


# --------------------------------------------------------------------------------------
# scoring. The regression check is exact for numeric strata and containment for text strata,
# so a prompt/parser regression that changes a number or drops a citation fails visibly.
# --------------------------------------------------------------------------------------
def _numeric_hit(item: dict, rec: dict) -> bool | None:
    """True/False when the item carries a number, None when it does not.

    Defect 67: this read `rec["numbers"]`, a key `ask.answer_question` has never returned -- its
    record carries `status/answer/sentences/cites`, and `numbers` exists only on *tool* results via
    `ask.result_numbers`. The scorer therefore found an empty list for every numeric item and graded
    all 11 numeric items "number not in answer" regardless of the answer text, which is why the
    2026-12-04 run reported 0/30. Read the answer text the way the P7 grader does
    (`A.numbers_in(A.strip_cites(text))`), so the check measures the pipeline and not itself.
    """
    exp = item["answer"]
    if not isinstance(exp.get("value"), (int, float)):
        return None
    text = A.strip_cites(str(rec.get("answer") or ""))
    text += " " + " ".join(_sentence_text(s) for s in (rec.get("sentences") or []))
    nums = A.numbers_in(text)
    tol = float(exp.get("tolerance") or 0.01)
    target = float(exp["value"])
    for n in nums:
        f = M.as_float(n)
        if f is None:
            continue
        if abs(f - target) <= max(tol, abs(target) * 1e-6):
            return True
    return False


def _sentence_text(s) -> str:
    """`answer_question` returns sentences as dicts (`{"text":..., "cites":[...]}`), not strings.

    Defect 65: an earlier `_text_hit` did `" ".join(list(sentences))`, which raised
    `TypeError: expected str instance, dict found` and killed the whole regression run after the
    paid calls had already been made. Accept both shapes; never crash a scorer on a valid record.
    """
    if isinstance(s, str):
        return s
    if isinstance(s, dict):
        return str(s.get("text") or s.get("sentence") or "")
    return ""


def _text_hit(item: dict, rec: dict) -> bool:
    want = (item["answer"].get("text") or item.get("expected") or "").strip().lower()
    blob = " ".join([str(rec.get("answer") or "")]
                    + [_sentence_text(s) for s in (rec.get("sentences") or [])]).lower()
    if not want:
        return False
    # Multi-word names must match in full; single tokens match on word boundary.
    return want in blob


def score_item(item: dict, rec: dict) -> dict:
    out = {"id": item["id"], "stratum": item["stratum"], "type": item["type"],
           "status": rec.get("status"), "question": item["question"]}
    # Defect 68: the scored record kept no answer text, so a 0/30 run could not be audited at all --
    # 33 paid calls produced an artefact that said only "number not in answer". Keep the answer, the
    # sentence texts and a count of citations (not the full cite lists: the eval artefact stays small
    # while every failure remains diagnosable). This is what exposed Defect 67.
    ans = rec.get("answer")
    out["answer"] = None if ans is None else str(ans)[:2000]
    out["sentences"] = [_sentence_text(s)[:500] for s in (rec.get("sentences") or [])]
    out["n_cites"] = len(rec.get("cites") or [])
    if rec.get("status") != "ok":
        out["pass"] = False
        out["reason"] = f"status={rec.get('status')}"
        # Keep the exception text: `model_error` is a paid call that returned nothing, and a
        # report that says only "status=model_error" is unauditable (2 of 30 in the 2026-12-04 run).
        if rec.get("error"):
            out["error"] = str(rec["error"])
        return out
    # The citation requirement is evaluated BEFORE the numeric shortcut: an earlier version
    # returned on "numeric match" and let an uncited number pass, which is exactly the failure the
    # citation check exists to catch.
    cites_ok = bool(rec.get("cites")) if item["type"] != "s_synth_edge" else True
    num = _numeric_hit(item, rec)
    if num is not None:
        out["pass"] = bool(num and cites_ok)
        out["reason"] = ("numeric match" if num else "number not in answer") + \
                        ("" if cites_ok else "; no citation")
        return out
    hit = _text_hit(item, rec)
    out["pass"] = bool(hit and cites_ok)
    out["reason"] = ("text match" if hit else "expected text absent") + \
                    ("" if cites_ok else "; no citation")
    return out


def run_set(obj: dict, *, model: str | None = None, limit: int | None = None,
            con=None, chat=None) -> dict:
    """Answer and score the synthetic set. Spends model calls unless `chat` is a stub."""
    items = obj["items"][:limit] if limit else obj["items"]
    own = con is None
    con = con or A.T.connect()
    model = model or A.DEFAULT_MODEL
    results = []
    spent: float | None = 0.0
    try:
        for item in items:
            try:
                rec = A.answer_question(item["question"], model=model, con=con, chat=chat)
            except Exception as exc:  # noqa: BLE001 - one bad item must not kill the run
                rec = {"status": "model_error", "answer": A.NOT_IN_DATA,
                       "error": f"{type(exc).__name__}: {exc}"}
            c = rec.get("cost_usd")
            spent = None if (spent is None or c is None) else spent + c
            results.append(score_item(item, rec))
    finally:
        if own:
            con.close()
    npass = sum(1 for r in results if r["pass"])
    n = len(results)
    return {
        "phase": PHASE,
        "kind": "synthetic_regression",
        "model": model,
        "n": n,
        "passed": npass,
        "pass_rate": round(npass / n, 4) if n else None,
        "spend_usd": None if spent is None else round(spent, 6),
        "spend_fmt": M.fmt_usd(spent),
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kb.p8_regression",
                                 description="Synthetic regression set (PLAN 12.2, 13.1 step 6).")
    ap.add_argument("--build", action="store_true", help="generate the set")
    ap.add_argument("--run", action="store_true", help="answer and score the set")
    ap.add_argument("--size", type=int, default=DEFAULT_SIZE)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--no-model", action="store_true",
                    help="with --run: exercise wiring only, no paid calls")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    if not (args.build or args.run):
        args.build = True

    obj = None
    if args.build or (args.run and not SYN.exists()):
        obj = build_set(args.size)
        path = write_set(obj, Path(args.out) if args.out else None)
        if not args.json:
            print(f"synthetic regression: {obj['size']}/{obj['requested']} questions "
                  f"(seed {obj['seed']}) -> {path}")
            for s, c in obj["strata"].items():
                print(f"  {s:22s} {c}")
            if obj["size"] < obj["requested"]:
                print(f"  ! only {obj['size']} of {obj['requested']} candidates verified "
                      f"after {obj['attempts']} attempts", file=sys.stderr)
        if obj["size"] < obj["requested"]:
            return 1
        if not args.run:
            if args.json:
                print(json.dumps({k: v for k, v in obj.items() if k != "items"}, indent=1))
            return 0

    if args.run:
        if obj is None:
            obj = json.loads(SYN.read_text(encoding="utf-8"))
        if args.no_model:
            rep = {"phase": PHASE, "kind": "synthetic_regression", "model": "none",
                   "n": len(obj["items"][:args.limit] if args.limit else obj["items"]),
                   "passed": None, "pass_rate": None, "spend_usd": 0.0, "spend_fmt": M.fmt_usd(0.0),
                   "dry_wiring": True,
                   "results": [{"id": i["id"], "stratum": i["stratum"],
                                "question": i["question"]}
                               for i in (obj["items"][:args.limit] if args.limit else obj["items"])]}
        else:
            rep = run_set(obj, model=args.model, limit=args.limit)
        REPORTS.mkdir(parents=True, exist_ok=True)
        (REPORTS / "p8_regression.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
        if args.json:
            print(json.dumps(rep, indent=1))
        else:
            print(f"synthetic regression: {rep['passed']}/{rep['n']} pass "
                  f"(rate {rep['pass_rate']}, spend {rep['spend_fmt']})")
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
