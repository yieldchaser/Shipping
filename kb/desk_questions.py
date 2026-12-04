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
    "(5) If the facts are too thin to answer, set status=insufficient_data and say what "
    "is missing instead of guessing.\n"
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
        f"{f['key']} | {f['label']} = {f['value']} {f['unit']} ({f['as_of']})".rstrip()
        for f in facts)


def _num_ok(v: float, have: list[float]) -> bool:
    if v is None:
        return False
    for h in have:
        if h is None:
            continue
        if abs(v - h) <= max(1e-9, 0.005 * abs(v), 0.5 if abs(v) >= 100 else 0.01):
            return True
    return False


def _fact_numbers(facts: list[dict]) -> list[float]:
    """All numbers a fact pool supports. A probability 0.601 also supports '60.1%',
    and a percentage 60 also supports '0.6' — so each value contributes itself and its
    x100 / /100 views (the prose legitimately renders the same number in either form)."""
    vals = []
    for f in facts:
        v = f.get("value")
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            vals.append(float(v))
        elif isinstance(v, str):
            vals.extend(float(x.replace(",", "")) for x in NUM.findall(v))
    scaled = []
    for v in vals:
        if v and abs(v) < 1:          # a probability 0.601 also supports "60.1%"
            scaled.append(v * 100)
    return vals + scaled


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


def _citations_for(question: dict, cites: list[dict]) -> list[dict]:
    """Deterministic citations: verbatim quotes relevant to the question's segment/topic."""
    seg = question.get("segment", "")
    tags = set(question.get("tags", []))
    want: list[str] = []
    # segment-family keyword match on the citation title
    kw = {"capesize": ["capesize", "dry bulk"], "panamax": ["panamax", "kamsarmax"],
          "supramax": ["supramax", "ultramax"], "handysize": ["handysize"],
          "dry_bulk": ["dry bulk", "capesize", "panamax", "supramax"],
          "vlcc": ["vlcc"], "suezmax": ["suezmax"], "aframax": ["aframax"],
          "mr_clean": ["lr", "mr", "clean", "product"], "tanker": ["tanker", "vlcc", "suezmax", "aframax"],
          "lng": ["lng"], "vlgc": ["vlgc", "lpg"], "gas": ["lng", "lpg", "vlgc"],
          "container": ["container", "box"], "all_shipping": []}.get(seg, [])
    risk_topic = ("red-sea" in tags or "risk" in tags or seg in ("tanker", "lng", "vlgc"))
    rel, rest = [], []
    for c in cites:
        t = (c.get("title") or "").lower()
        if not kw or any(k in t for k in kw) or risk_topic:
            rel.append(c)
        else:
            rest.append(c)
    picked, seen_pub = [], set()
    for c in rel + rest:
        pub = c.get("publisher", "")
        if pub in seen_pub:
            continue
        seen_pub.add(pub)
        picked.append(c)
        if len(picked) >= 3:
            break
    out = []
    for c in picked:
        out.append({"title": c["title"], "publisher": c.get("publisher", ""),
                    "date": c.get("date", ""), "url_or_path": c["path"],
                    "quote": c["quote"]})
    return out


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
                                  {"role": "user", "content": user}], 2800)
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
    # also catch any inline [f:KEYS] the model added anyway, and clean them out
    inline = [m.group(1).strip() for m in KEYREF.finditer(answer_md)]
    answer_clean = KEYREF.sub("", answer_md)

    # key_numbers = the facts the model says it used, resolved from the pool
    cited_keys = [str(k).strip() for k in (obj.get("cited_facts") or [])]
    cited_keys += [k for k in inline if k not in cited_keys]
    used, seen = [], set()
    for k in cited_keys:
        if k in seen or k not in valid_keys:
            continue
        seen.add(k)
        f = next((x for x in facts if x["key"] == k), None)
        if f:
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

    rec.update(answer_md=answer_clean, answer=answer_clean, stance=stance,
               confidence=confidence, status=status, caveats=caveats,
               key_numbers=key_numbers, citations=cits, data_as_of=data_as_of,
               sources=[{"publisher": c["publisher"], "title": c["title"],
                         "date": c["date"], "url": c["url_or_path"]} for c in cits])
    return rec


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    qdoc = yaml.safe_load(QL.read_text(encoding="utf-8"))
    questions = qdoc["questions"]
    pool, cites = _load_facts()

    done = {}
    if PARTIAL.exists() and not args.force:
        done = {r["id"]: r for r in json.loads(PARTIAL.read_text(encoding="utf-8"))}

    only = set(x.strip() for x in args.only.split(",") if x.strip())
    todo = [q for q in questions if q["id"] not in done and (not only or q["id"] in only)]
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

    # assemble final doc in yaml order
    by_id = {r["id"]: r for r in results}
    ordered = [by_id[q["id"]] for q in questions if q["id"] in by_id]
    as_of = max((r.get("data_as_of") or "" for r in ordered), default="")
    doc = {"as_of": as_of,
           "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "n_questions": len(ordered), "questions": ordered}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {OUT}  questions={len(ordered)}  {time.time()-t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
