"""W7 step 2 — build data/kb_site/desk.json (Desk Questions).

Pipeline per question (kb/desk_questions.yaml):
  1. select the fact pool = every fact in kb/state/desk/facts.json whose group is
     one of the question's `facts:` prefixes;
  2. ask the model (enclave deepseek-v4-flash) for a 120-250 word analyst note,
     a stance, a confidence and caveats, referencing numbers by their fact KEY;
  3. deterministically resolve key_numbers from the fact pool (value/unit/as_of/
     source_path come from the fact, never the model);
  4. validate every number token in the prose against the fact pool — a number the
     facts do not contain is dropped from the sentence (anti-fabrication);
  5. attach citations = verbatim quotes from files that carry prose (case-study
     broker text, alert evidence, now-flags), verified as real substrings.

Output is a SUPERSET of the W6 Research-tab schema so research.js renders it:
  top: {as_of, built_at, n_questions, questions: [...]}
  each: {id, question, answer, segment, category, answer_md, stance, confidence,
         key_numbers:[{label,value,unit,as_of,source_path}], citations:[{title,
         publisher,date,url_or_path,quote}], data_as_of, built_at, status,
         caveats, sources, tags, updated}

Resumable: writes kb/state/desk/desk.partial.json after each question; a re-run
skips ids already present there.

Run:  python -m kb.desk_questions [--limit N] [--only id1,id2] [--force]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import llm_runner as LR  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
QL = ROOT / "kb" / "desk_questions.yaml"
FACTS = ROOT / "kb" / "state" / "desk" / "facts.json"
PARTIAL = ROOT / "kb" / "state" / "desk" / "desk.partial.json"
OUT = ROOT / "data" / "kb_site" / "desk.json"

DRAFT_MODEL = "deepseek-v4-flash"
NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
KEYREF = re.compile(r"\[f:([^\]]+)\]")
# a unit fragment that trails a stripped number: "%", "pts", "pct", "USD m", "USD"
_UNIT_TAIL = re.compile(r"\s*(%|pts\b|pt\b|pct\b|USD m\b|USD\b|days\b)")

SYSTEM = (
    "You are a senior dry-bulk / tanker / gas shipping analyst writing a short weekly "
    "desk note. You are given a FIXED set of facts, each on one line as "
    "`KEY | label = value unit (as_of)`. Rules:\n"
    "(1) Use ONLY these facts. Never introduce a number that is not printed in them; do "
    "not round, scale or invent. Write numbers exactly as printed (e.g. a probability "
    "given as 0.601 stays 0.601, or write 60.1% of 0.601).\n"
    "(2) Write 120-250 words of plain analyst prose (markdown ok, no headings, no citation "
    "handles in the prose). Say what the numbers mean and give a view, not just a list.\n"
    "(3) In `cited_facts` list the KEY of every fact whose number you used in the prose, "
    "copied exactly (e.g. \"cycle.capesize.p_peak\"). This is how the desk audits the maths.\n"
    "(4) stance is one of bullish|neutral|bearish|n/a; confidence high|medium|low.\n"
    "(5) Calibrated wording: when a probability is within 0.05 of a zone cut (e.g. "
    "P(peak) 0.601 against a 0.6 cut), call the zone call borderline, never \"firmly\" "
    "or \"clearly\" in it. Never use intensifiers (firmly, strongly, sharply, "
    "decisively, massively, clearly) that the numbers do not support.\n"
    "(6) A fact line ending `[STALE]` is more than 14 days older than the newest data: "
    "when you use it write \"as of <its date>\" explicitly next to the number and do "
    "not present it as current.\n"
    "(7) If the facts are too thin to answer, set status=insufficient_data and say what "
    "is missing instead of guessing.\n"
    "(8) When facts disagree, the one with the LATER as_of date is the current reading; "
    "compare the as_of dates literally (2026-12-04 is later than 2026-11-07). Lead with the "
    "latest reading, mention an older one only as context with its date, and never call an "
    "older fact \"more recent\". A tone built on fewer than 5 broker calls is thin: say so.\n"
    "Reply as a single JSON object: "
    '{"answer_md": "...", "cited_facts": ["KEY", ...], "stance": "...", "confidence": "...", '
    '"status": "ok|partial|insufficient_data", "caveats": ["..."]}.'
)


def _load_facts() -> tuple[list[dict], list[dict]]:
    doc = json.loads(FACTS.read_text(encoding="utf-8"))
    return doc["facts"], doc["citations"]


def _select(pool: list[dict], prefixes: list[str]) -> list[dict]:
    out = []
    for f in pool:
        g = f["group"]
        if any(g == p or g.startswith(p + ".") or p.startswith(g + ".") or g == p
               for p in prefixes):
            out.append(f)
    return out


def _fact_lines(facts: list[dict]) -> str:
    return "\n".join(
        f"{f['key']} | {f['label']} = {f['value']} {f['unit']} ({f['as_of']})"
        f"{' [STALE]' if f.get('stale') else ''}".rstrip()
        for f in facts)


def _num_ok(v: float, have: list[float]) -> bool:
    if v is None:
        return False
    for h in have:
        if h is None:
            continue
        tol = max(1e-9, 0.005 * abs(v), 0.5 if abs(v) >= 100 else 0.01)
        if abs(v - h) <= tol:
            return True
        # a signed fact (-6.6) is legitimately quoted as a magnitude ("6.6 pts")
        if abs(abs(v) - abs(h)) <= tol and v >= 0:
            return True
    return False


def _fact_numbers(facts: list[dict]) -> list[float]:
    """All numbers a fact pool supports. A probability 0.601 also supports '60.1%',
    and a signed change -6.6 is legitimately quoted as '6.6 pts' — so each value
    contributes itself, its magnitude, and its x100 view (the prose renders the same
    number in any of these forms)."""
    vals = []
    for f in facts:
        v = f.get("value")
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            vals.append(float(v))
        elif isinstance(v, str):
            vals.extend(float(x.replace(",", "")) for x in NUM.findall(v))
    extra = []
    for v in vals:
        extra.append(abs(v))
        if v and abs(v) < 1:                  # a probability 0.601 also supports "60.1%"
            extra += [v * 100, abs(v) * 100]
    return vals + extra


def _is_data_claim(tok: str, text: str, start: int) -> bool:
    """Is this numeric token a data claim the anti-fabrication rule governs?

    A claim is a value that reads as market data: it has a decimal point, carries a
    unit decoration ($, %, per-day), or is a large number (>=100). A bare 1-2 digit
    integer sitting inside prose ("6-month horizon", "Q1", "n=22", "the 2 basins") is
    structural, not a data value, and stripping it mangles the sentence without
    protecting anything. This mirrors the rule's intent: no *number you assert about
    the market* may be unsourced.
    """
    after = text[start + len(tok):start + len(tok) + 1]
    before = text[start - 1:start] if start else ""
    if "." in tok:
        return True
    if before == "$" or after == "%":
        return True
    try:
        v = abs(float(tok.replace(",", "")))
    except ValueError:
        return True
    if 1900 <= v <= 2100:      # a bare year is a date reference, not a market value
        return False
    return v >= 100


def _strip_bad_numbers(text: str, have: list[float]) -> tuple[str, int]:
    base = KEYREF.sub(lambda m: " " * len(m.group(0)), text)
    spans = []
    for m in NUM.finditer(base):
        tok = m.group(0)
        if not _is_data_claim(tok, base, m.start()):
            continue
        if not _num_ok(_to_f(tok), have):
            a, b = m.start(), m.end()
            # absorb an adjacent leading sign so removal never orphans a "-"/"$"
            while a > 0 and base[a - 1] in "-$ ":
                a -= 1
            # absorb a trailing unit fragment so removal never leaves "down %" or "a USD m increase"
            rest = base[b:]
            um = _UNIT_TAIL.match(rest)
            if um:
                b += um.end()
            spans.append((a, b))
    if not spans:
        return text, 0
    merged: list[tuple[int, int]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    parts, last = [], 0
    for a, b in merged:
        parts.append(text[last:a])
        last = b
    parts.append(text[last:])
    return "".join(parts), len(spans)


def _to_f(tok: str) -> float | None:
    try:
        return float(tok.replace(",", "").rstrip("."))
    except ValueError:
        return None


def _value_in_prose(value, prose_nums: list[float]) -> bool:
    """Does a fact's value (or its %/magnitude rendering) appear in the prose numbers?
    Mirrors _fact_numbers so a value cited as '60.1%' or '6.6' matches a 0.601/-6.6 fact."""
    try:
        v = float(str(value).replace(",", "").replace("%", "").strip())
    except (TypeError, ValueError):
        return False
    forms = [v, abs(v)]
    if v and abs(v) < 1:
        forms += [v * 100, abs(v) * 100]
    return any(_num_ok(x, prose_nums) for x in forms)


_UNIT = r"(?:%|pts?\b|pct\b|USD\s+m\b|USD\b|days\b)"


def _tidy(text: str) -> str:
    """Repair cosmetic damage a number-strip can leave: an orphaned unit (a unit with
    no digit in front of it), a dangling preposition, spaces before punctuation. A unit
    that still follows a number is left alone."""
    orphan = r"(?<!\d)(?<!\d\s)" + _UNIT
    text = re.sub(r"\b(fell|rose|dropped|gained|up|down|change[sd]?|by|of|to|at)\s+" + orphan,
                  lambda m: "" if m.group(1) in ("by", "of", "to", "at") else m.group(1),
                  text)
    text = re.sub(orphan + r"(?=\s*[.,;:)])", "", text)
    text = re.sub(r"\b(a|an)\s+" + _UNIT + r"\s+(?=increase|decrease|gain|drop|rise|fall)",
                  "", text)
    text = re.sub(r"\ba\s+(?=increase|decrease|gain|drop|rise|fall)", "", text)
    text = re.sub(r"\s+(?=[.,;:)])", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def _str_in_prose(value, answer: str) -> bool:
    """A non-numeric fact (a call breakdown '2up/6down/3flat', an ISO date) is cited
    if its text appears verbatim in the prose, or as a leading '/'-segment prefix
    (prose shortens '2up/5down/2flat' to '2up/5down')."""
    if not isinstance(value, str):
        return False
    s = value.strip()
    answer = answer or ""
    if len(s) < 4 or s.replace(".", "").isdigit():
        return False
    if s in answer:
        return True
    if "/" in s:
        segs = s.split("/")
        for k in range(2, len(segs)):        # '2up/5down', etc.
            pref = "/".join(segs[:k])
            if len(pref) >= 5 and pref in answer:
                return True
    return False


_SEG_KW = {"capesize": ["capesize", "cape"], "panamax": ["panamax", "kamsarmax"],
           "supramax": ["supramax", "ultramax", "handysize"], "handysize": ["handysize"],
           "dry_bulk": ["dry bulk", "drybulk", "capesize", "panamax", "supramax", "bdi"],
           "vlcc": ["vlcc", "crude"], "suezmax": ["suezmax"], "aframax": ["aframax"],
           "mr_clean": ["product", "clean", "lr1", "lr2", "mr"],
           "tanker": ["tanker", "vlcc", "suezmax", "aframax", "crude"],
           "lng": ["lng"], "vlgc": ["vlgc", "lpg"], "gas": ["lng", "lpg", "vlgc"],
           "container": ["container", "containers", "box"]}
_TAG_KW = {"iron-ore": ["iron ore"], "coal": ["coal"], "grain": ["grain", "grains", "soybean"],
           "crude": ["crude"], "red-sea": ["red sea", "bab el", "houthi"], "hormuz": ["hormuz"],
           "panama": ["panama"], "sanctions": ["sanction", "shadow fleet"],
           "congestion": ["congestion"], "demolition": ["demolition", "scrap"],
           "newbuild": ["newbuild", "newbuilding"], "orderbook": ["orderbook", "order book"],
           "s&p": ["second-hand", "secondhand", "s&p"], "ffa": ["ffa", "forward"],
           "period": ["period"], "bdry": ["bdry"], "bwet": ["bwet"]}
# topic tags: a match on one of these must hit the topic word, not just the segment
_TOPIC_TAGS = {"iron-ore", "coal", "grain", "red-sea", "hormuz", "panama", "sanctions",
               "congestion", "demolition", "newbuild", "orderbook", "s&p"}


def _has_word(text: str, words: list[str]) -> bool:
    return any(re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", text) for w in words)


def _citations_for(question: dict, cites: list[dict]) -> list[dict]:
    """Deterministic citations: verbatim quotes that are actually about the question.

    Pool order of preference: recent broker statements (library now-flags), KB alerts,
    then trough/peak case studies -- the latter only for history / cycle / timing
    questions. A quote must name the question's segment (or its topic word for topic
    questions such as iron ore or Red Sea). No fallback: an off-topic quote is worse than
    none (W17 audit: 22 answers cited an unrelated 2019 Aframax case study)."""
    seg = question.get("segment", "")
    tags = {str(t).lower() for t in question.get("tags", [])}
    seg_kw = _SEG_KW.get(seg, [])
    topic_kw = [w for t in tags & _TOPIC_TAGS for w in _TAG_KW[t]]
    extra_kw = [w for t in tags - _TOPIC_TAGS for w in _TAG_KW.get(t, [])]
    history = bool(tags & {"history", "analogues", "trough", "peak", "cycle", "timing"})
    broker_q = bool(tags & {"brokers", "sentiment", "wording", "alerts"})

    def rank(c):
        path = c.get("path", "")
        return 0 if "now.json" in path else 1 if "alerts.json" in path else 2

    def relevant(c):
        text = ((c.get("title") or "") + " " + (c.get("quote") or "")).lower()
        if "case_studies" in c.get("path", "") and not history:
            return False
        if topic_kw:
            return _has_word(text, topic_kw)
        if seg_kw or extra_kw:
            title = (c.get("title") or "").lower()
            # case-study titles name their segment; keep those to the question's segment
            if "case_studies" in c.get("path", ""):
                return _has_word(title, seg_kw)
            return _has_word(text, seg_kw + extra_kw)
        # all-shipping questions: broker statements / alerts only, never case studies
        return broker_q and "case_studies" not in c.get("path", "")

    picked, seen = [], set()
    for c in sorted((c for c in cites if relevant(c)), key=lambda c: (rank(c), -_date_key(c))):
        key = (c.get("publisher", ""), c.get("title", ""))
        if key in seen:
            continue
        seen.add(key)
        picked.append(c)
        if len(picked) >= 3:
            break
    return [{"title": c["title"], "publisher": c.get("publisher", ""),
             "date": c.get("date", ""), "url_or_path": c["path"], "quote": c["quote"]}
            for c in picked]


def _date_key(c: dict) -> int:
    d = re.sub(r"[^0-9]", "", str(c.get("date") or ""))[:8]
    return int(d.ljust(8, "0")) if d else 0


def _verify_quote(c: dict) -> bool:
    p = ROOT / c["url_or_path"]
    try:
        txt = " ".join(p.read_text(encoding="utf-8").split())
    except Exception:
        return False
    q = " ".join(str(c["quote"]).split())
    return q in txt if q else False


def _has_number(facts: list[dict]) -> bool:
    return any(isinstance(f.get("value"), (int, float)) for f in facts)


def build_one(question: dict, pool: list[dict], cites: list[dict], chat) -> dict:
    facts = _select(pool, question.get("facts", []))
    valid_keys = {f["key"] for f in facts}
    have = _fact_numbers(facts)
    built = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rec = {"id": question["id"], "question": question["q"], "segment": question.get("segment", ""),
           "category": question.get("category", ""), "tags": question.get("tags", []),
           "built_at": built, "updated": built[:10]}

    if not facts:
        rec.update({k: None for k in ("answer_md", "stance", "confidence")})
        rec.update(answer="No source facts selected for this question.",
                   status="insufficient_data",
                   caveats=["No facts matched the configured fact groups."],
                   key_numbers=[], citations=[], data_as_of="", sources=[])
        return rec

    user = (f"Question: {question['q']}\n\n"
            f"Facts (use ONLY these):\n{_fact_lines(facts)}\n\n"
            "Write the JSON object now.")
    try:
        body = chat(DRAFT_MODEL, [{"role": "system", "content": SYSTEM},
                                  {"role": "user", "content": user}], 4096)
        text = body["choices"][0]["message"]["content"]
    except Exception as exc:  # noqa: BLE001
        rec.update(answer_md="", stance="n/a", confidence="low", status="insufficient_data",
                   answer="Drafting failed.", caveats=[f"{type(exc).__name__}: {exc}"],
                   key_numbers=[], citations=[], data_as_of="", sources=[])
        return rec

    obj = {}
    try:
        obj = LR.parse_json_object(text)
    except Exception:  # noqa: BLE001
        m = re.search(r"\{.*\}", text or "", re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
            except Exception:  # noqa: BLE001
                obj = {}

    answer_md = str(obj.get("answer_md") or "").strip()
    status = str(obj.get("status") or "ok").strip()
    stance = str(obj.get("stance") or "n/a").strip()
    confidence = str(obj.get("confidence") or "low").strip()
    caveats = [str(c) for c in (obj.get("caveats") or [])][:4]

    # anti-fabrication: drop data numbers not backed by the fact pool
    answer_md, n_bad = _strip_bad_numbers(answer_md, have)
    if n_bad:
        caveats.append(f"Builder removed {n_bad} unsupported number(s) from the draft.")
    answer_md = _tidy(answer_md)
    # also catch any inline [f:KEYS] the model added anyway, and clean them out
    inline = [m.group(1).strip() for m in KEYREF.finditer(answer_md)]
    answer_clean = KEYREF.sub("", answer_md)

    # key_numbers = the facts the model says it used, PLUS any other pool fact whose
    # value actually appears in the prose — the model under-cites, and the desk audit
    # must trace every number in the answer to a sourced fact, not just the ones named.
    cited_keys = [str(k).strip() for k in (obj.get("cited_facts") or [])]
    cited_keys += [k for k in inline if k not in cited_keys]
    prose_nums = [_to_f(m.group(0)) for m in NUM.finditer(answer_clean)]
    prose_nums = [x for x in prose_nums if x is not None]
    used, seen = [], set()
    for f in facts:
        k = f["key"]
        hit = (k in cited_keys or _value_in_prose(f.get("value"), prose_nums)
               or _str_in_prose(f.get("value"), answer_clean))
        if not hit or k in seen:
            continue
        seen.add(k)
        used.append(f)
    # cited keys that resolve to a fact always ship, even if their number was stripped
    for k in cited_keys:
        if k in seen or k not in valid_keys:
            continue
        f = next((x for x in facts if x["key"] == k), None)
        if f:
            seen.add(k)
            used.append(f)
    key_numbers = [{"label": f["label"], "value": f["value"], "unit": f["unit"],
                    "as_of": f["as_of"], "source_path": f["source_path"]} for f in used]

    answer_clean = re.sub(r"\s+([.,;])", r"\1", answer_clean)
    answer_clean = re.sub(r"[ \t]{2,}", " ", answer_clean).strip()

    cits = [c for c in _citations_for(question, cites) if _verify_quote(c)]

    data_dates = [f["as_of"] for f in facts if f["as_of"]]
    data_as_of = max(data_dates) if data_dates else (cits[0]["date"] if cits else "")

    if status not in ("ok", "partial", "insufficient_data"):
        status = "ok"
    if not answer_clean or (status == "ok" and not key_numbers and _has_number(facts)):
        status = "partial"
    # a model that hedges to insufficient_data but still wrote a sourced note answered
    # partially; record that honestly rather than discarding a usable answer
    if status == "insufficient_data" and len(answer_clean.split()) >= 80 and len(key_numbers) >= 3:
        status = "partial"

    rec.update(answer_md=answer_clean, answer=answer_clean, stance=stance,
               confidence=confidence, status=status, caveats=caveats,
               key_numbers=key_numbers, citations=cits, data_as_of=data_as_of,
               sources=[{"publisher": c["publisher"], "title": c["title"],
                         "date": c["date"], "url": c["url_or_path"]} for c in cits])
    return rec


def rederive_one(rec: dict, question: dict, pool: list[dict]) -> dict:
    """Re-resolve key_numbers for an existing record from the fact pool WITHOUT an LLM.
    Keeps the shipped key_numbers and adds every pool fact whose value now appears in
    the prose. Also drops obvious unit fragments left by an earlier strip."""
    facts = _select(pool, question.get("facts", []))
    answer = rec.get("answer_md") or ""
    # NOTE: prose was already stripped at build time; do NOT re-strip here (re-running
    # would re-mangle an already-clean answer). Only resolve key_numbers.
    prose_nums = [x for x in (_to_f(m.group(0)) for m in NUM.finditer(answer)) if x is not None]

    used, seen = [], set()
    for kn in rec.get("key_numbers", []):          # keep the model's cited facts as-is
        sig = (kn.get("label"), str(kn.get("value")))
        if sig not in seen:
            seen.add(sig)
            used.append(kn)
    for f in facts:                                 # add every prose-matched pool fact
        sig = (f["label"], str(f["value"]))
        if sig in seen:
            continue
        v = f.get("value")
        if not (_value_in_prose(v, prose_nums) or _str_in_prose(v, answer)):
            continue
        seen.add(sig)
        used.append({"label": f["label"], "value": v, "unit": f["unit"],
                     "as_of": f["as_of"], "source_path": f["source_path"]})
    out = dict(rec)
    out["answer_md"] = answer
    out["answer"] = answer
    out["key_numbers"] = used
    if out.get("status") == "partial" and answer and used:
        out["status"] = "ok"
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--rederive", action="store_true",
                    help="re-resolve key_numbers from saved prose, no LLM calls")
    args = ap.parse_args(argv)

    qdoc = yaml.safe_load(QL.read_text(encoding="utf-8"))
    questions = qdoc["questions"]
    pool, cites = _load_facts()

    if args.rederive:
        done = {r["id"]: r for r in json.loads(PARTIAL.read_text(encoding="utf-8"))}
        qmap = {q["id"]: q for q in questions}
        results = [rederive_one(r, qmap[r["id"]], pool) if r["id"] in qmap else r
                   for r in done.values()]
        for r in results:  # citations are deterministic: refresh them from the pool too
            q = qmap.get(r["id"])
            if q is None:
                continue
            cits = [c for c in _citations_for(q, cites) if _verify_quote(c)]
            r["citations"] = cits
            r["sources"] = [{"publisher": c["publisher"], "title": c["title"],
                             "date": c["date"], "url": c["url_or_path"]} for c in cits]
        PARTIAL.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        _assemble(results, questions)
        for r in results:
            print(f"{r['id']}: status={r['status']} nums={len(r['key_numbers'])}")
        return 0

    done = {}
    if PARTIAL.exists() and not args.force:
        done = {r["id"]: r for r in json.loads(PARTIAL.read_text(encoding="utf-8"))}

    only = set(x.strip() for x in args.only.split(",") if x.strip())
    # --only rebuilds exactly the named ids (even if already done), keeping the rest
    if only:
        todo = [q for q in questions if q["id"] in only]
    else:
        todo = [q for q in questions if q["id"] not in done]
    if args.limit:
        todo = todo[:args.limit]

    def _chat(model, messages, max_tokens):
        for attempt in range(3):
            try:
                return LR.chat(model, messages, max_tokens=max_tokens)
            except Exception:  # noqa: BLE001
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))

    t0 = time.time()
    results = list(done.values())
    for i, q in enumerate(todo, 1):
        rec = build_one(q, pool, cites, _chat)
        results = [r for r in results if r["id"] != rec["id"]] + [rec]
        PARTIAL.parent.mkdir(parents=True, exist_ok=True)
        PARTIAL.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[{i}/{len(todo)}] {rec['id']}: status={rec['status']} stance={rec['stance']} "
              f"nums={len(rec['key_numbers'])} cites={len(rec['citations'])} words={len(rec['answer_md'].split())}")

    _assemble(results, questions)
    print(f"wrote {OUT}  questions={len(results)}  {time.time()-t0:.1f}s")
    return 0


def _assemble(results: list[dict], questions: list[dict]) -> None:
    by_id = {r["id"]: r for r in results}
    ordered = [by_id[q["id"]] for q in questions if q["id"] in by_id]
    dates = [r.get("data_as_of") or "" for r in ordered]
    iso = [x for x in dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", x)]
    as_of = max(iso) if iso else max(dates, default="")
    doc = {"as_of": as_of,
           "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "n_questions": len(ordered), "questions": ordered}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
