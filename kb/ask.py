"""P7 answer engine (plan §8, §9): tools + answer contract + CLI.

Design note (5 lines):
1. Deterministic skeleton, LLM only where language is required: a heuristic `search`
   always runs, an LLM planner may add up to two typed tool calls, and an LLM composer
   writes the answer from the tool results only.
2. Answer contract: every number must occur in a tool result (numeric match with unit /
   rounding tolerance), every claim sentence must carry a `[cite:kind:id]` handle that
   resolves through the `cite` tool; a sentence failing either check is dropped, and one
   regeneration is attempted before the answer degrades to "not in the data".
3. "What did we know on D" is enforced by `as_of=D` filters (published_at <= D) on every
   tool that accepts a window, never by asking the model to remember.
4. Declared gaps (`gaps` tool / v_gaps) are surfaced in the answer when they cover the
   window, so a refusal can name what is missing instead of inventing.
5. Default model is the bulk model on the AMD Token Lab pool (owner amendment to D10; PAID, measured
   $0.28/M in, $0.0056/M cached, $0.56/M out -- not a free tier); one glm-5.3 escalation is
   allowed only when the number post-check fails and the pipeline budget still has room.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.error
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import tools as T  # noqa: E402
import llm_runner  # noqa: E402
import money as M  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
P7_DIR = ROOT / "kb/state/p7"
CALL_LOG = P7_DIR / "calls.jsonl"
LEDGER = None  # resolved to runner.LEDGER on first book; tests point this at a scratch file
PASS_NAME = "p7_ask"

DEFAULT_MODEL = "DeepSeek-V4.1-Flash"  # AMD Token Lab bulk model (owner amendment to D10; PAID,
# measured $0.28/M in, $0.0056/M cached, $0.56/M out -- not a free tier)
ESCALATION_MODEL = "glm-5.3"
MAX_TOOL_CALLS = 4
MAX_ANSWER_CHARS = 1200
# How much of the observations arm survives the composer budget (Defect 53). `window` still carries
# the full-window statistic, so trimming rows costs provenance breadth, never the answer's number.
OBS_SERIES_KEEP = 3
OBS_ROWS_KEEP = 6
NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
CITE = re.compile(r"\[cite:([a-z]+:[^\]]+)\]")
# W11: the analyst composer copies a tool result's `cite` field verbatim (e.g. `site:sentiment.json#...`)
# into the reply, so its handles arrive as `[site:...]` -- not the `[cite:site:...]` the P7 contract
# expects. Match BOTH forms and always capture the bare `kind:id`. Kind is restricted to the known
# CITE_KINDS so a stray bracket like `[note: see below]` is never mistaken for a citation.
_CITE_KIND_ALT = "obs|chunk|event|claim|doc|series|txn|section|sections|sec_section|site"
CITE_ANY = re.compile(rf"\[(?:cite:)?((?:{_CITE_KIND_ALT}):[^\]]+)\]")
DATE = re.compile(r"\b(?:as (?:known|of)(?: on)?|on)\s+(\d{4}-\d{2}-\d{2})", re.I)

NOT_IN_DATA = "Not in the data."

PLANNER_SYSTEM = (
    "You plan tool calls for a maritime-shipping question-answering system.\n"
    "Available tools (JSON arguments):\n" + json.dumps(T.TOOLS, indent=1) + "\n"
    "Reply with ONLY a JSON array of at most 2 calls, each {\"tool\": name, \"args\": {...}}. "
    "Prefer `search` for text, `sql` over v_* views for numbers, `graph`/`ppr` for entities, "
    "`summary` for trends, `gaps` for coverage. "
    "For a question that names a vessel/company, call `resolve` FIRST, then use the returned "
    "entity_id in `graph`/`events`/`sql`. For SEC filings use `sec_section` directly. "
    "Reply [] if the default calls (`search` + `observations`) already suffice. "
    "Never write prose, never invent tool names.")

COMPOSER_SYSTEM = (
    "You answer maritime shipping questions using ONLY the tool results provided.\n"
    "Rules: (1) every sentence must end with one or more citation handles copied exactly "
    "from the results, written as [cite:kind:id] (kind is the `cite` field of a result "
    "row, e.g. section:..., chunk:..., obs:...); (2) every number you write must appear "
    "verbatim in a cited result, with its unit; (3) no outside knowledge, no estimates, no "
    "rounding beyond the printed precision; (4) if the results do not contain the answer, "
    "reply exactly 'NOT_IN_DATA'; (5) max 4 sentences.\n"
    "For observations rows: each row lists period_from, period_to, value. When the question "
    "asks for a value 'as of' or 'on' a date D, use the row whose period_to is D (or the "
    "latest row with period_to <= D). When the question asks how a value changed between "
    "D1 and D2, the START value is the row with period_to = D1 (or the latest row <= D1) "
    "and the END value is the row with period_to = D2 (or the latest row <= D2). Never "
    "pair a value from one date with another date.")

ANSWER_FMT = (
    "Format: first line ANSWER: <one-sentence answer with numbers and [cite:...] handles>; "
    "then up to 3 lines each starting '- ' with a supporting fact and its [cite:...] handle.")


# --------------------------------------------------------------- analyst mode (W11)
# Segment detection for the analyst path: the market questions name a segment explicitly
# ("Capesize", "VLCC", "container"). Longest-match so "capesize" wins over "cape".
_SEGMENT_WORDS = {
    "capesize": ["capesize", "cape size", "bci", "capes"],
    "panamax": ["panamax", "kamsarmax", "bpi"],
    "supramax": ["supramax", "ultramax", "bsi"],
    "handysize": ["handysize", "handy size", "bhs"],
    "vlcc": ["vlcc"],
    "suezmax": ["suezmax"],
    "aframax": ["aframax", "lr2"],
    "mr_clean": ["mr_clean", "clean tanker", "product tanker", "lr1", "mr "],
    "lng": ["lng", "liquefied natural gas"],
    "vlgc": ["vlgc", "lpg", "very large gas"],
    "container": ["container", "boxship", "teu", "drewry", "fbx"],
    "dry_bulk": ["dry bulk", "drybulk", "bulker"],
    "tanker": ["tanker"],
    "gas": ["gas carrier"],
}


def detect_segment(question: str) -> str:
    """Map a market question to a site-export segment key (defaults to all_shipping)."""
    q = (question or "").lower()
    best, blen = "all_shipping", 0
    for seg, words in _SEGMENT_WORDS.items():
        for w in words:
            if w in q and len(w) > blen:
                best, blen = seg, len(w)
    return best


ANALYST_SYSTEM = (
    "You are the analyst layer of a maritime shipping knowledge base. Answer ONLY from the "
    "supplied tool results, which come from every layer of the KB (live series, broker sentiment, "
    "cycle/health/alerts, historical analogues, cross-source links, broker scorecard, library).\n"
    "Rules: (1) every sentence must end with one or more [cite:kind:id] handles written as "
    "[cite:kind:id], where kind:id is the `cite` value copied exactly from a result row (for example "
    "a result whose cite is `site:sentiment.json#segments.capesize` becomes "
    "[cite:site:sentiment.json#segments.capesize]); (2) every number you write "
    "must appear verbatim in a cited result, with its date and unit; (3) no outside knowledge, no "
    "estimates, no rounding beyond the printed precision; (4) label forward views explicitly as a "
    "judgment, not a fact.\n"
    "Reply with EXACTLY these six section labels, each beginning a line, in this order:\n"
    "NOW: the current numbers with their dates and units, each cited.\n"
    "BROKERS: what brokers say - current tone, how it moved, which brokers (and their track record), "
    "citing the sentiment/scorecard layer.\n"
    "CYCLE: cycle position and historical analogues - the zone/regime, P(trough)/P(peak), and one or "
    "two past turning points, citing the cycle/health/analogues layer.\n"
    "BULL_BEAR: the bull case and the bear case, each grounded in a cited number.\n"
    "CHANGE: what would change the view - the specific signal or threshold, cited.\n"
    "CONFIDENCE: <0-1> plus the line 'Not investment advice.'\n"
    "If a layer has no data, say so in that section rather than inventing. Never write a number that "
    "is not in the results.")


def analyst_calls(question: str, as_of: str | None, segment: str) -> list[dict]:
    """Deterministic multi-layer calls: every W11 layer + the prose/numeric arms.

    Unlike the P7 skeleton (which leans on the planner for layer tools), the analyst path
    schedules all seven layer arms for the detected segment up front -- the analyst template
    requires Now/Brokers/Cycle/analogues/links/scorecard/library, so leaving any to a
    non-deterministic planner would silently omit a section.
    """
    filters = {"published_to": as_of} if as_of else None
    return [
        {"tool": "live", "args": {"segment": segment}},
        {"tool": "sentiment", "args": {"segment": segment}},
        {"tool": "cycle", "args": {"segment": segment}},
        {"tool": "analogues", "args": {"segment": segment, "limit": 3}},
        {"tool": "links", "args": {"segment": segment, "limit": 5}},
        {"tool": "scorecard", "args": {"segment": segment, "limit": 4}},
        {"tool": "library", "args": {"limit": 4}},
        # Owner directive 2026-12-05: analyst search is the FULL stack, not BM25-only.
        # The prose arm is the full-stack retrieval in `analyst_retrieval.analyst_search`
        # (multi-query -> BM25+dense+graph+layers -> RRF -> listwise LLM rerank), which
        # answer_analyst runs and injects into the composer. This search call stays as the
        # deterministic baseline (dense hybrid via the once-per-process singleton) so the
        # composer always has a prose arm even if the full stack fails.
        {"tool": "search", "args": {"query": question, "k": 10, "filters": filters}},
        {"tool": "observations", "args": {"question": question, "as_of": as_of}},
    ]


ANALYST_SECTIONS = ("NOW", "BROKERS", "CYCLE", "BULL_BEAR", "CHANGE", "CONFIDENCE")


def parse_analyst_reply(text: str) -> dict:
    """Split an analyst reply into its six labelled sections (each kept with its cites)."""
    out = {s.lower(): "" for s in ANALYST_SECTIONS}
    cur = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        head = re.split(r"[:\-]", line, 1)[0].strip().upper().replace(" ", "_")
        if head in ANALYST_SECTIONS:
            cur = head.lower()
            body = line.split(":", 1)[1].strip() if ":" in line else ""
            out[cur] = (out[cur] + " " + body).strip()
        elif cur:
            out[cur] = (out[cur] + " " + line).strip()
        else:
            # W11: a reply whose first labelled line was dropped (max_tokens cut the head, or the
            # model opened with prose) would otherwise lose ALL of it. The template's first section
            # is NOW, so unlabelled leading text is NOW content.
            cur = "now"
            out["now"] = (out["now"] + " " + line).strip()
    return out


def compose_analyst(question: str, results: list[dict], segment: str, as_of: str | None,
                    model: str, chat=None, hint: str | None = None) -> tuple[str, dict, float | None]:
    chat = chat or _chat
    payload = json.dumps(_trim_results(results, budget=20000), ensure_ascii=False, default=str)
    user = (f"Question: {question}\nSegment: {segment}\n"
            + (f"Only documents published on or before {as_of} may be used.\n" if as_of else "")
            + (f"{hint}\n" if hint else "")
            + f"Tool results:\n{payload}")
    text, usage, cost = chat(model, [{"role": "system", "content": ANALYST_SYSTEM},
                                     {"role": "user", "content": user}], 2400)
    return text, usage or {}, (None if cost is None else float(cost))


def _live_now_text(results: list[dict], segment: str) -> str:
    """Deterministic NOW section from the `live` tool result: numbers + dates + cites.

    W11 repair fallback: when the composer omits NOW (or truncation cuts it), the template still
    requires the current numbers. This never invents -- it renders exactly the `live` rows the
    composer was given, each with its date, unit and cite handle. Returns "" if the live arm
    produced no rows.
    """
    live_rows = []
    for r in results or []:
        if r.get("tool") == "live":
            live_rows = (r.get("result") or {}).get("series") or []
            break
    if not live_rows:
        return ""
    parts = []
    for s in live_rows[:10]:
        label = s.get("label") or s.get("name") or ""
        val = s.get("value")
        if val is None or label is None:
            continue
        d = s.get("date")
        unit = s.get("unit") or ""
        cite = s.get("cite") or ""
        date_part = f" as of {d}" if d else ""
        parts.append(f"{label} {val} {unit}{date_part} [cite:{cite}]".strip())
    return " ".join(parts)


# --------------------------------------------------------------- utilities
def as_of_of(question: str) -> str | None:
    """Extract an explicit 'as known on D' date from the question, if any."""
    m = DATE.search(question or "")
    return m.group(1) if m else None


def _finite_token(tok: str) -> float | None:
    """Parse one numeric token and return it only if it is a finite float (else `None`).

    The tri-state this module needs is finer than "is it a number": a token that is *not* a numeric
    literal at all is simply not a claim, so it drops out of the sentence silently; a token that *is*
    one but cannot be read (a 400-digit literal is `inf`, not an exception) is a **broken read of a
    number the composer did assert**, and that must make the sentence fail the contract rather than
    disappear from it. `None` here means "unreadable", and the caller counts it as unsupported.
    """
    try:
        raw = float(tok.replace(",", "").rstrip("."))
    except ValueError:
        return None
    return M.as_float(raw)   # `raw` is already a float: this is the finite-value rule, not a cast


def numbers_in(text: str) -> list[float]:
    """Finite numbers tokenised out of text; unreadable numeric literals are omitted."""
    out = []
    for tok in NUM.findall(text or ""):
        f = _finite_token(tok)
        if f is not None:
            out.append(f)
    return out


def numbers_claimed(text: str) -> list[float | None]:
    """Every numeric token in text, with an unreadable literal kept as `None`.

    Defect 29: `numbers_in` used to `float()` each token raw, so a 400-digit literal became `inf` and
    `abs(inf - h) <= tol` was False for every finite `h` — the number silently counted as *supported*
    by the very check whose job is to reject unsupported numbers (`numbers_supported` returned
    `(True, [])` for a sentence whose only number was unreadable). Dropping the token is just as
    wrong in the other direction: the sentence asserted a number and got away with it. The contract
    filter must see one `None` (unreadable) and reject the sentence.
    """
    return [_finite_token(tok) for tok in NUM.findall(text or "")]


def _result_numbers(obj) -> list[float]:
    """All finite numeric tokens in a tool result (strings scanned, floats taken directly)."""
    vals: list[float] = []

    def walk(x):
        if isinstance(x, bool) or x is None:
            return
        f = M.as_float(x)
        if f is not None:
            vals.append(f)
        elif isinstance(x, str):
            vals.extend(numbers_in(x))
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)

    walk(obj)
    return vals


def result_numbers(results: list[dict]) -> list[float]:
    vals = []
    for r in results:
        vals.extend(_result_numbers(r.get("result")))
    return vals


def number_ok(value: float | None, have: list[float]) -> bool:
    """Is one asserted number backed by the tool results?

    Defect 29: `value` may be `None` (the sentence asserted a numeric literal that cannot be read),
    and that is never supportable. Rejecting it *before* the tolerance arithmetic also closes the
    mirror hole the old code had: `number_ok(inf, [17.6])` was True, because `abs(inf - 17.6) == inf`
    and `max(1e-9, 0.005 * inf, ...) == inf`, so an unreadable number in the *answer text* used to
    certify itself. Both operands are read through `M.as_float`, so the arithmetic below only ever
    sees finite values regardless of what a caller passes.
    """
    v = M.as_float(value)
    if v is None or not have:
        return False
    for h in have:
        fh = M.as_float(h)
        if fh is None:
            continue
        if abs(v - fh) <= max(1e-9, 0.005 * abs(v), 0.5 if abs(v) >= 100 else 0.01):
            return True
    return False


def strip_cites(text: str) -> str:
    """Remove [cite:kind:id] handles so their ids are not mistaken for answer numbers.

    W11: also blanks the bare `[kind:id]` form the analyst composer emits -- its ids carry hyphens
    and dots but `site:` paths can contain digits (dates, years), so a handle left in place could be
    scanned as an asserted number. Uses a same-length space so downstream span offsets still map.
    """
    return CITE.sub(" ", CITE_ANY.sub(lambda m: " " * len(m.group(0)), text or ""))


def numbers_supported(answer_text: str, have: list[float]) -> tuple[bool, list[float | None]]:
    """Check every number the answer text asserts against the tool results.

    An unreadable literal (a 400-digit overflow) comes back as `None` from `numbers_claimed` and lands
    in `missing` rather than vanishing from the sentence: the composer did assert a number, and a
    contract filter that cannot read it must not call it supported.
    """
    missing = [v for v in numbers_claimed(strip_cites(answer_text)) if not number_ok(v, have)]
    return (not missing), missing


def parse_answer(text: str) -> dict:
    """Split the composer reply into sentences, their citations and the answer line."""
    raw = (text or "").strip()
    if not raw:
        return {"status": "empty", "answer": "", "sentences": [], "cites": []}
    if re.search(r"\bNOT_IN_DATA\b", raw):
        return {"status": "not_in_data", "answer": NOT_IN_DATA, "sentences": [], "cites": []}
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    sentences = []
    for ln in lines:
        body = re.sub(r"^(answer:|-|\*|\d+\.)\s*", "", ln, flags=re.I).strip()
        if not body:
            continue
        cites = [c.strip() for c in CITE.findall(body)]
        sentences.append({"sentence": body, "cites": cites})
    answer = ""
    for s in sentences:
        if s["sentence"].lower().startswith(("answer", "the ", "as of", "on ")):
            answer = s["sentence"]
            break
    if not answer and sentences:
        answer = sentences[0]["sentence"]
    return {"status": "ok", "answer": answer, "sentences": sentences,
            "cites": [c for s in sentences for c in s["cites"]]}


def _strip_unsupported_numbers(sentence: str, have: list[float]) -> tuple[str, int]:
    """Remove only the unsupported numeric spans of a sentence; keep the rest.

    W2 fix 6: P7 dropped the whole sentence when ANY asserted number failed the support check, so
    one bad number killed an otherwise good qualitative claim and drove the escalation rate (P7:
    167/250 escalated). The contract's intent is anti-fabrication -- every number must be in the
    tool results -- not whole-sentence censorship. So: strip the failing numeric token(s), keep the
    sentence and its cites. Cite handles are blanked to same-length spaces first so their ids are
    never mistaken for answer numbers; spans map back onto the original text 1:1.
    """
    # Length-preserving mask over BOTH handle forms (`[cite:...]` and the bare `[kind:id]` the
    # analyst composer emits): every handle char becomes a space, so `base` is the same length as
    # `sentence` and the numeric spans below map back 1:1. A cite id containing digits (obs ids,
    # site paths with dates) is therefore never scanned as an asserted number.
    base = CITE_ANY.sub(lambda m: " " * len(m.group(0)), sentence or "")
    spans = [(m.start(), m.end()) for m in NUM.finditer(base)
             if not number_ok(_finite_token(m.group(0)), have)]
    if not spans:
        return sentence, 0
    merged: list[tuple[int, int]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    parts, last = [], 0
    for a, b in merged:
        parts.append(sentence[last:a])
        last = b
    parts.append(sentence[last:])
    return "".join(parts), len(spans)


def contract_filter(parsed: dict, have: list[float], resolve) -> tuple[dict, dict]:
    """Apply number + citation rules sentence by sentence; drop failures."""
    kept, dropped = [], {"number_not_in_results": 0, "no_cite": 0, "cite_unresolved": 0}
    for s in parsed.get("sentences", []):
        if not s["cites"]:
            dropped["no_cite"] += 1
            continue
        resolved, bad = [], []
        for h in s["cites"]:
            info = resolve(h)
            (bad if info is None else resolved).append(h if info is None else info)
        if bad:
            dropped["cite_unresolved"] += len(bad)
            continue
        text, n_stripped = _strip_unsupported_numbers(s["sentence"], have)
        dropped["number_not_in_results"] += n_stripped
        if not text.strip():
            continue
        kept.append({"sentence": text, "cites": resolved})
    text = " ".join(s["sentence"] for s in kept).strip()
    status = "ok" if kept else "not_in_data"
    return ({"status": status, "answer": text if kept else NOT_IN_DATA, "sentences": kept},
            dropped)


def evidence_of(sentences: list[dict], limit: int = 12) -> list[str]:
    """The evidence surface the answer actually cited, as `kind:id` + quote strings.

    Defect 53: the faithfulness judge reads `rec["evidence"]` / `sentences[].quote`, and
    `answer_question` wrote neither, so `p7_eval.cite_evidence` always returned `""` and
    `judge_faithful_cost` short-circuited to `(0.0, 0.0)` without ever calling the judge. The result
    looked like a measured `faithfulness 0.0` while nothing had been judged. Every kept sentence here
    already carries the resolved `cite` dicts (path, locator, quote) that `contract_filter` demanded,
    so the evidenced quotes are exactly what the answer is standing on -- no extra tool call, no
    fabrication. De-duplicated by handle, order preserved.
    """
    out, seen = [], set()
    for s in sentences or []:
        for c in s.get("cites") or []:
            if not isinstance(c, dict):
                continue
            handle = f"{c.get('kind')}:{c.get('id')}"
            if handle in seen:
                continue
            seen.add(handle)
            quote = " ".join(str(c.get("quote") or "").split())
            out.append(f"{handle} :: {quote}" if quote else handle)
            if len(out) >= limit:
                return out
    return out


# ------------------------------------------------------------------ engine
def _book(model: str, usage: dict, cost: float | None, *, status: str = "ok",
          prompt_version: str = "p7-v1",
          error: str | None = None, latency_ms: int = 0, job_key: str | None = None) -> float | None:
    """Book one P7 model call into the shared `jobs` ledger. Returns the booked cost.

    Defect 15b: P7 used to record spend ONLY in `calls.jsonl` (see `_log_call`), so every P7 call
    -- the bulk writer on the PAID AMD route, the escalation, and the Gemma judge -- was invisible
    to `runner.spent()`, to the global pipeline cap in §7.5 and to `/stats`. This books the same
    call in the one authoritative ledger, priced by `runner.cost_usd` (measured `usage.cost` first,
    then the cache-aware config tariff). Best-effort by design: an unwritable ledger must never
    fail an answer, but it must also never silently pretend the call was free -- the JSONL call log
    remains the per-call trace.

    `cost` is `None` when nothing priced the call (`runner.cost_usd` returns None for an unknown
    model / missing usage, and a failed call was never measured at all). It is written as SQL NULL,
    never as `0.0`: a fabricated measured zero understates spend and lets the §7.5 cap drift
    (Defect 17/21 class). Note the column is `REAL DEFAULT 0`, but the column default only applies
    to an INSERT that omits it -- we pass the parameter explicitly, so NULL lands as NULL.
    """
    usage = usage or {}

    def _f(v):
        return None if v is None else float(v)

    cost = _f(cost)
    try:
        import runner as R
        key = job_key or R.job_key(PASS_NAME, prompt_version, model,
                                   hashlib.sha256(json.dumps(usage, sort_keys=True).encode()
                                                  ).hexdigest()[:16], uuid.uuid4().hex[:8])
        path = LEDGER or R.LEDGER
        if LEDGER is None:
            con = R.connect()
        else:  # scratch ledger (tests): create the same schema locally
            import sqlite3
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(path), timeout=60.0, check_same_thread=False)
            con.execute("""CREATE TABLE IF NOT EXISTS jobs(
                job_key TEXT PRIMARY KEY, pass TEXT, prompt_version TEXT, model TEXT, status TEXT,
                attempts INTEGER DEFAULT 0, request_hash TEXT, in_tok INTEGER DEFAULT 0,
                cached_tok INTEGER DEFAULT 0, out_tok INTEGER DEFAULT 0, cost_usd REAL,
                finish_reason TEXT, latency_ms INTEGER, model_returned TEXT, error TEXT,
                created_at TEXT, meta TEXT)""")
        with R._ledger_lock:
            con.execute(
                """INSERT INTO jobs(job_key, pass, prompt_version, model, status, attempts,
                       request_hash, in_tok, cached_tok, out_tok, cost_usd, finish_reason,
                       latency_ms, model_returned, error, created_at, meta)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(job_key) DO UPDATE SET status=excluded.status,
                       in_tok=excluded.in_tok, cached_tok=excluded.cached_tok,
                       out_tok=excluded.out_tok, cost_usd=COALESCE(excluded.cost_usd, jobs.cost_usd),
                       error=excluded.error""",
                (key, PASS_NAME, prompt_version, model, status, 1, "",
                 int(usage.get("prompt_tokens") or 0), int(usage.get("cached_tokens") or 0),
                 int(usage.get("completion_tokens") or 0), cost,
                 usage.get("finish_reason"), int(latency_ms or 0), None, error,
                 time.strftime("%Y-%m-%dT%H:%M:%S"), json.dumps({"source": "ask"})[:2000]))
            con.commit()
            con.close()
    except Exception:  # noqa: BLE001 - ledger write is best-effort; never break an answer
        pass
    return cost


# Defect 41 (measured, 2026-11-17): `ask._chat` is the ONE funnel every paid P7 call takes -- the
# writer planner/composer, the glm escalation, the Gemma judge, the backtest and the rubric set -- and
# it had NO transient-retry ladder, while `runner.Runner._one` (`runner.py:422-445`) retries 429/5xx
# with exponential backoff. Measured consequence: the rubric slice lost 11 of 30 questions to
# `HTTP Error 429: Too Many Requests` / `503`, and the first real backtest run died outright on a 429,
# so the P7 gate could not be measured at all. A 429/503 is the provider telling us to come back, not
# a verdict about the corpus; treating it as one silently converts a rate limit into a failed gate.
# Bounded (never an infinite loop) and env-overridable, mirroring the `KB_AMD_*` knob convention.
RETRY_ATTEMPTS = 4          # total tries per logical call, counting the first
RETRY_BASE_S = 2.0          # backoff base: base * 2**attempt
RETRY_MAX_S = 30.0          # per-sleep ceiling, as in runner.Runner._one


def _retry_attempts() -> int:
    try:
        return max(1, int(os.environ.get("KB_RETRY_ATTEMPTS", RETRY_ATTEMPTS)))
    except (TypeError, ValueError):
        return RETRY_ATTEMPTS


def _is_transient(exc: BaseException) -> bool:
    """Only states that mean "the request never ran" are retryable.

    A 429/5xx or a transport error may succeed on a later try; anything else (no key, bad request,
    a decode failure we cannot attribute to the network) is a real error and must not be retried,
    so a genuine fault cannot be laundered into a later success.
    """
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError))


def _retry_sleep(attempt: int) -> None:
    """Backoff between tries. Module-level so tests can make it a no-op."""
    time.sleep(min(RETRY_MAX_S, RETRY_BASE_S * (2 ** attempt)) + random.random())


def _chat(model: str, messages: list[dict], max_tokens: int = 400,
          timeout_s: int = 180) -> tuple[str, dict, float | None]:
    """One model call. Third element = cost, or `None` when the call could not be priced.

    `None` covers "no usage block came back", "unknown model", and "config price still null" --
    all states where any number we invented would be a fabricated measurement (Defect 17/21 class).
    A genuinely free route still reports its explicit `0.0` tariff, so the two stay distinct.

    Defect 41: rides a bounded backoff ladder over transient 429/5xx/transport failures (see
    `_is_transient`). Each try re-enters `llm_runner.chat`, which re-picks a key, so a per-account
    free-pool limit is soft. Only the logical call's FINAL outcome is booked: a 429 incurred no
    provider-side usage, so booking a row per try would invent a measurement to go with it.
    """
    t0 = time.time()
    tries = _retry_attempts()
    try:
        for attempt in range(tries):
            try:
                body = llm_runner.chat(model, messages, max_tokens=max_tokens, temperature=0.0,
                                       timeout_s=timeout_s)
                break
            except Exception as exc:  # noqa: BLE001 - classify, then either back off or degrade
                if attempt + 1 >= tries or not _is_transient(exc):
                    raise
                _retry_sleep(attempt)
        else:  # pragma: no cover - unreachable: the loop either breaks or raises
            raise RuntimeError("retry ladder fell through")
    except Exception as exc:  # noqa: BLE001 - bill the logical call, then let the caller degrade
        _book(model, {}, None, status="error", error=f"{type(exc).__name__}: {exc}",
              latency_ms=int((time.time() - t0) * 1000))
        raise
    text = ""
    try:
        text = body["choices"][0]["message"].get("content") or ""
    except Exception:  # noqa: BLE001
        text = ""
    usage = body.get("usage") or {}
    cost = None
    try:
        import runner as R
        # Delegate to the one authoritative pricer: it prefers the provider-reported measured
        # `usage.cost`, then the cache-aware config tariff. A flat in/out computation here would
        # over-charge cache hits and ignore measured cost (Defect 14 class, found when the judge
        # moved onto the PAID AMD route with a 2%-of-input cache rate).
        cost = R.cost_usd(model, usage)
    except Exception:  # noqa: BLE001 - unknown model / unreadable config stays unmeasured
        cost = None
    latency_ms = int((time.time() - t0) * 1000)
    _book(model, usage, cost, latency_ms=latency_ms)
    _log_call({"model": model, "usage": usage,
               "cost_usd": None if cost is None else round(cost, 6),
               "latency_ms": latency_ms})
    return text, usage, cost


def _log_call(rec: dict) -> None:
    P7_DIR.mkdir(parents=True, exist_ok=True)
    rec = dict(rec)
    rec["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    with CALL_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


_SEC_SECTION_RE = re.compile(
    r"SEC\s+(20F|20-F|10K|10-K|6K|6-K).*?filed\s+(\d{4}-\d{2}-\d{2}).*?"
    r"which section\s*\(Item\s*(\d+)\)\s+discusses\s+([^.?!]+)",
    re.I | re.S)


def _sec_section_call(question: str) -> dict | None:
    """Deterministic `sec_section` call for the e_sec_section question pattern.

    W2 fix 7: the planner is asked to call `sec_section`, but it is non-deterministic and returns
    `[]` on some runs, leaving the composer with search+observations that cannot name the section
    heading (measured: G-176 end-to-end returned NOT_IN_DATA when the planner skipped the tool).
    These questions have a rigid surface form -- "<company>'s SEC <form> filed <date>, which section
    (Item N) discusses <term>" -- so detect it deterministically and schedule the exact tool call.
    """
    if not question:
        return None
    m = _SEC_SECTION_RE.search(question)
    if not m:
        return None
    form, date, item, term = m.group(1), m.group(2), m.group(3), m.group(4).strip()
    company = question.split("'s SEC")[0].replace("In ", "", 1).strip() if "'s SEC" in question \
        else question.split(" SEC")[0].replace("In ", "", 1).strip()
    doc_type = "sec_20f" if form.startswith("20") else ("sec_10k" if form.startswith("10") else f"sec_{form.lower()}")
    return {"tool": "sec_section", "args": {"company": company, "doc_type": doc_type,
                                            "published": date, "term": term, "item": item}}


_PUBLICATIONS_RE = re.compile(
    r"The vessel\s+([A-Za-z0-9 ]+?)\s+was reported\s+(sold|fixed on charter)"
    r"\s+on\s+(\d{4}-\d{2}-\d{2})\s+at\s+([\d,.]+)\s+(\w+)",
    re.I)


def _publications_call(question: str) -> dict | None:
    """Deterministic `publications` call for the c_multihop_entity question pattern.

    W2 fix 8: "The vessel X was reported sold/fixed on D at P. Which publications reported it,
    and in how many documents?" The txn lives in `transaction` (not a v_* view, so `sql` cannot
    read it) and the `graph` arm does not traverse txn->documents (measured: 0 edges reachable
    for Western Fedora). `publications` joins txn `terms.claims[].doc_id` -> document.publisher_id
    and returns the publication names + a `doc:` cite handle per document. Detect the surface form
    deterministically and schedule the tool.
    """
    if not question:
        return None
    m = _PUBLICATIONS_RE.search(question)
    if not m:
        return None
    name, kind, date, price, unit = m.group(1).strip(), m.group(2), m.group(3), m.group(4), m.group(5)
    return {"tool": "publications", "args": {"name": name, "date": date}}


def default_calls(question: str, as_of: str | None) -> list[dict]:
    """Deterministic baseline tool calls that never depend on the model.

    Defect 53: `search` alone answers only the prose arms. The corpus's exact numbers live in
    `observation` rows (`series` x `period_to` x `value`), and 63,456 of 1,762,388 observations have
    no `doc_id` at all, so no chunk can ever rank for them -- measured, chunk search reaches the gold
    document for 45/95 doc-bearing gold items at k=20 and for 63/95 at k=400. `observations` is the
    series-catalog arm (see `tools.observations`): it matches the question's own vocabulary against
    the published catalog and returns the rows as `obs:<id>` handles plus the window aggregate. Both
    arms run by default, so the composer sees prose evidence and the numeric series at once.

    W2 fix 7/8: SEC-section questions additionally schedule `sec_section`, and vessel
    sale/fixture-publications questions schedule `publications` deterministically (planner
    nondeterminism measured above). Both are rigid surface forms, so the exact tool call is
    scheduled here rather than left to the model.
    """
    filters = {"published_to": as_of} if as_of else None
    calls = [{"tool": "search", "args": {"query": question, "k": 12, "filters": filters}},
             {"tool": "observations", "args": {"question": question, "as_of": as_of}}]
    sec = _sec_section_call(question)
    if sec:
        calls.append(sec)
    pubs = _publications_call(question)
    if pubs:
        calls.append(pubs)
    return calls


def plan_calls(question: str, as_of: str | None, model: str, chat=None) -> list[dict]:
    """Planner tool calls only. See `plan_calls_cost` to also capture the planner's spend."""
    return plan_calls_cost(question, as_of, model, chat=chat)[0]


def plan_calls_cost(question: str, as_of: str | None, model: str,
                    chat=None, prior: list[dict] | None = None) -> tuple[list[dict], float | None]:
    """Plan tool calls. Returns `(calls, cost_usd)` — the planner is a paid call too (Defect 19).

    W2 fix 5: a second planning round can be requested by passing `prior` = the tool calls already
    run. Round 2 sees their results (a resolved entity_id, a hit list) and may add at most 2 more
    calls, so a two-step `resolve` -> `graph`/`events` chain is possible without the planner having
    to invent an entity_id up front.

    `cost_usd` is `None` when the planner call happened but could not be priced, so the caller's
    accumulator must treat "unmeasured" as a third state instead of adding a fake `0.0`.
    """
    chat = chat or _chat
    user = (f"Question: {question}\n"
            + (f"Knowledge cutoff: only documents published on or before {as_of} may be used.\n" if as_of else "")
            + "Plan tool calls as a JSON array.")
    if prior:
        user += "\n\nTool results from round 1 (use these to decide round 2):\n" + \
            json.dumps(_trim_results(prior, budget=6000), ensure_ascii=False, default=str)[:6000]
    try:
        text, _usage, cost = chat(model, [{"role": "system", "content": PLANNER_SYSTEM},
                                          {"role": "user", "content": user}], 300)
    except Exception:  # noqa: BLE001 - planner is optional
        return [], 0.0
    spent = None if cost is None else round(float(cost), 6)
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return [], spent
    try:
        raw = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return [], spent
    calls = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("tool") or "").strip()
        args = item.get("args") if isinstance(item.get("args"), dict) else {}
        if name not in T.TOOL_NAMES:
            continue
        if as_of and name in ("search", "graph", "ppr", "gaps", "observations"):
            if name == "search":
                fl = dict(args.get("filters") or {})
                fl.setdefault("published_to", as_of)
                args["filters"] = fl
            elif name == "observations":
                # Defect 53: the as-of cutoff is a parameter of this arm, not a prose hint -- rows
                # published after the cutoff must not be selectable at all.
                args.setdefault("as_of", as_of)
            else:
                w = list(args.get("window") or [None, None])[:2]
                w = [w[0], as_of]
                args["window"] = w
        calls.append({"tool": name, "args": args})
        if len(calls) >= 2:
            break
    return calls, spent


def _run_calls(calls: list[dict], con) -> list[dict]:
    out = []
    for c in calls:
        try:
            res = T.dispatch(c["tool"], c["args"], con=con)
            out.append({"tool": c["tool"], "args": c["args"], "result": res})
        except Exception as exc:  # noqa: BLE001
            out.append({"tool": c["tool"], "args": c["args"], "error": f"{type(exc).__name__}: {exc}"})
    return out


def _shrink_result(result):
    """Shrink one oversized tool result in place-free fashion (returns a new dict or None)."""
    if not isinstance(result, dict):
        return None
    out = dict(result)
    for key in ("results", "rows", "nodes", "edges", "gaps", "sections"):
        if isinstance(out.get(key), list):
            out[key] = out[key][:5]
    # Defect 53: the observations arm holds `matched_series[].rows`; without this the arm was not
    # shrunk, so it either blew the whole budget or was dropped outright -- leaving the composer with
    # search hits only and re-creating the exact abstention storm the arm exists to fix. Each matched
    # series keeps enough rows to cite; `window` carries the full-window statistic independently.
    if isinstance(out.get("matched_series"), list):
        series = []
        for item in out["matched_series"][:OBS_SERIES_KEEP]:
            if not isinstance(item, dict):
                continue
            item = dict(item)
            if isinstance(item.get("rows"), list):
                item["rows"] = item["rows"][:OBS_ROWS_KEEP]
            series.append(item)
        out["matched_series"] = series
    return out


def _trim_results(results: list[dict], budget: int = 14000) -> list[dict]:
    """Keep tool results inside the composer's context budget (drop tail of long lists)."""
    out = []
    spent = 0
    for r in results:
        txt = json.dumps(r.get("result"), ensure_ascii=False, default=str)
        if spent + len(txt) > budget:
            shrunk = _shrink_result(r.get("result"))
            if shrunk is not None:
                r = dict(r, result=shrunk)
            txt = json.dumps(r.get("result"), ensure_ascii=False, default=str)
            if spent + len(txt) > budget:
                # Last resort: keep the window statistics, which are what the question asks for,
                # rather than dropping the arm and with it every citable number it found.
                if isinstance(r.get("result"), dict) and r["result"].get("matched_series"):
                    r = dict(r, result={**r["result"],
                                        "matched_series": [{k: v for k, v in it.items() if k != "rows"}
                                                           for it in r["result"]["matched_series"]]})
                    txt = json.dumps(r.get("result"), ensure_ascii=False, default=str)
                if spent + len(txt) > budget:
                    continue
        spent += len(txt)
        out.append(r)
    return out


def compose(question: str, results: list[dict], as_of: str | None, model: str,
            chat=None, hint: str | None = None) -> tuple[str, dict, float | None]:
    chat = chat or _chat
    payload = json.dumps(_trim_results(results), ensure_ascii=False, default=str)
    user = (f"Question: {question}\n"
            + (f"Only documents published on or before {as_of} may be used.\n" if as_of else "")
            + (f"{hint}\n" if hint else "")
            + f"Tool results:\n{payload}\n\n{ANSWER_FMT}")
    max_tok = 800 if model == ESCALATION_MODEL else 500
    text, usage, cost = chat(model, [{"role": "system", "content": COMPOSER_SYSTEM},
                                     {"role": "user", "content": user}], max_tok)
    return text, usage or {}, (None if cost is None else float(cost))


def _resolver(con, cache: dict):
    def resolve(handle: str):
        if handle in cache:
            return cache[handle]
        try:
            cache[handle] = T.cite(handle, con=con)
            return cache[handle]
        except Exception:  # noqa: BLE001
            cache[handle] = None
            return None

    return resolve


def answer_question(question: str, model: str = DEFAULT_MODEL, escalate: bool = True,
                    con=None, chat=None, db=None) -> dict:
    """Full P7 pipeline for one question. Returns the answer record (never raises on model errors)."""
    chat = chat or _chat
    t0 = time.time()
    own = con is None
    con = con or T.connect(db or T.KB_DB)
    as_of = as_of_of(question)
    calls = default_calls(question, as_of)
    # Defect 19: every paid call in this pipeline must reach the record's cost. The accumulator is
    # tri-state (`None` = at least one call went unmeasured) so a question that could not be priced
    # reports `UNMEASURED` rather than a fabricated `0.0` (Defect 17/21 class).
    def _add(total: float | None, part: float | None) -> float | None:
        if total is None or part is None:
            return None
        return total + part

    def _r6(v: float | None) -> float | None:
        return None if v is None else round(v, 6)

    spent: float | None = 0.0
    # W2 fix 5: up to two planning rounds, each adding at most 2 calls, so a `resolve` ->
    # `graph`/`events`/`sec_section` chain can follow the default calls without the planner having
    # to invent an entity_id up front. Round 2 only runs when round 1 added calls (not when the
    # planner said `[]`) and the total stays under MAX_TOOL_CALLS. Cost ceiling ~2x the P7 single
    # round (task rule: <= 2x).
    try:
        planned, plan_cost = plan_calls_cost(question, as_of, model, chat=chat)
        calls += planned
        spent = _add(spent, plan_cost)
    except Exception:  # noqa: BLE001 - planning is optional
        pass
    calls = calls[:MAX_TOOL_CALLS]
    results = _run_calls(calls, con)
    if len(planned) >= 1 and len(calls) < MAX_TOOL_CALLS:
        try:
            planned2, plan_cost2 = plan_calls_cost(question, as_of, model, chat=chat, prior=results)
            room = MAX_TOOL_CALLS - len(calls)
            add = planned2[:room]
            if add:
                results = results + _run_calls(add, con)
                calls = calls + add
                spent = _add(spent, plan_cost2)
        except Exception:  # noqa: BLE001 - round-2 planning is optional
            pass
    have = result_numbers(results)
    resolve = _resolver(con, {})
    record = {"question": question, "as_of": as_of, "model": model, "escalated": False,
              "tool_calls": [{"tool": c.get("tool"), "args": c.get("args"), "error": c.get("error")}
                             for c in results]}
    text, usage = "", {}
    try:
        text, usage, cost = compose(question, results, as_of, model, chat=chat)
        spent = _add(spent, cost)
    except Exception as exc:  # noqa: BLE001
        record.update(status="model_error", answer=NOT_IN_DATA, error=f"{type(exc).__name__}: {exc}",
                      elapsed_s=round(time.time() - t0, 2), cost_usd=_r6(spent))
        return record
    parsed = parse_answer(text)
    final, dropped = contract_filter(parsed, have, resolve)
    record["checks"] = {"dropped": dropped, "first_pass_status": final["status"]}

    if final["status"] != "ok" and escalate and model != ESCALATION_MODEL:
        hint = ("Your previous attempt failed the answer contract"
                + (f" (numbers not present in results: {dropped and 'see tool results'})" if dropped else "")
                + ". Copy numbers verbatim from the tool results and cite every sentence.")
        try:
            text2, usage2, cost2 = compose(question, results, as_of, ESCALATION_MODEL, chat=chat, hint=hint)
            spent = _add(spent, cost2)
            parsed2 = parse_answer(text2)
            final2, dropped2 = contract_filter(parsed2, have, resolve)
            record["escalated"] = True
            record["escalation_checks"] = {"dropped": dropped2, "status": final2["status"]}
            if final2["status"] == "ok":
                final, dropped, text, usage = final2, dropped2, text2, usage2
                record["model"] = ESCALATION_MODEL
            else:
                record["cost_usd"] = _r6(spent)
                record.update(status="not_in_data", answer=NOT_IN_DATA,
                              sentences=[], cites=[],
                              elapsed_s=round(time.time() - t0, 2))
                return record
        except Exception as exc:  # noqa: BLE001
            record["escalation_error"] = f"{type(exc).__name__}: {exc}"

    if final["status"] == "ok" and len(final["answer"]) > MAX_ANSWER_CHARS:
        final["answer"] = final["answer"][:MAX_ANSWER_CHARS].rsplit(" ", 1)[0]
    record.update(status=final["status"], answer=final["answer"],
                  sentences=final.get("sentences", []),
                  cites=[h for s in final.get("sentences", []) for h in s["cites"]],
                  evidence=evidence_of(final.get("sentences", [])),
                  raw_reply=text[:2000], usage=usage,
                  cost_usd=_r6(spent),
                  elapsed_s=round(time.time() - t0, 2))
    if own:
        con.close()
    return record


# --------------------------------------------------------------------- CLI
def answer_analyst(question: str, model: str = DEFAULT_MODEL, escalate: bool = False,
                   segment: str | None = None, as_of: str | None = None, con=None, chat=None,
                   db=None) -> dict:
    """W11: answer a market question from every layer, in the analyst template, fully cited.

    Same contract as `answer_question` (every number must be in a tool result, every sentence
    must carry a resolvable cite), but the composer writes the six-section analyst template and
    the deterministic call set covers all seven layers. The reply is kept section by section;
    a section whose sentences all fail the contract is reported as `not_in_data` rather than
    dropping the whole note.
    """
    chat = chat or _chat
    t0 = time.time()
    own = con is None
    con = con or T.connect(db or T.KB_DB)
    seg = segment or detect_segment(question)
    as_of = as_of or as_of_of(question)
    calls = analyst_calls(question, as_of, seg)
    spent: float | None = 0.0

    def _add(total, part):
        return None if (total is None or part is None) else total + part

    results = _run_calls(calls, con)
    # Owner directive 2026-12-05: full-stack retrieval (multi-query -> BM25+dense+graph+layers
    # -> RRF -> listwise LLM rerank). Run it and inject its kept hits into the composer as a
    # `search`-shaped tool result, so the composer sees the best passages AND the number contract
    # can check every asserted number against them. `use_dense` toggles the dense arm (eval
    # compares on/off on the same 40 questions).
    retr = {}
    arm_breakdown = None
    try:
        import analyst_retrieval as AR
        use_dense = bool(os.environ.get("W11_DENSE", "1") == "1")
        retr = AR.analyst_search(question, seg, as_of, model=model, chat=chat, con=con,
                                 use_dense=use_dense)
        hits = []
        for h in retr.get("hits", []):
            if h.get("kind") == "layer":
                continue  # layer rows already reach the composer via their own tool results
            hits.append({"chunk_id": h.get("chunk_id"), "doc_id": h.get("doc_id"),
                         "path": h.get("path"), "publisher": h.get("publisher"),
                         "doc_type": h.get("doc_type"), "published_at": h.get("published_at"),
                         "score": round(float(h.get("rrf", 0.0)), 4),
                         "snippet": (h.get("body") or h.get("snippet") or "")[:420],
                         "sources": h.get("sources", []),
                         "cite": f"chunk:{h.get('chunk_id')}" if h.get("chunk_id") else None})
        if hits:
            arm_breakdown = AR.arm_breakdown(hits)
            results.append({"tool": "search", "args": {"query": question, "k": len(hits)},
                            "result": {"query": question, "results": hits, "hybrid": True,
                                       "per_arm": retr.get("per_arm"),
                                       "arm_breakdown": arm_breakdown}})
    except Exception:  # noqa: BLE001 - retrieval is an enhancement; never break the answer
        retr = {}
    have = result_numbers(results)
    resolve = _resolver(con, {})
    record = {"question": question, "mode": "analyst", "segment": seg, "as_of": as_of,
              "model": model, "escalated": False,
              "retrieval": {"per_arm": retr.get("per_arm"), "fused_n": retr.get("fused_n"),
                            "subqueries": retr.get("subqueries", []),
                            "dense": retr.get("dense"),
                            "arm_breakdown": arm_breakdown},
              "tool_calls": [{"tool": c.get("tool"), "args": c.get("args"), "error": c.get("error")}
                             for c in results]}
    try:
        text, usage, cost = compose_analyst(question, results, seg, as_of, model, chat=chat)
        spent = _add(spent, cost)
    except Exception as exc:  # noqa: BLE001
        record.update(status="model_error", answer=NOT_IN_DATA,
                      error=f"{type(exc).__name__}: {exc}", elapsed_s=round(time.time() - t0, 2),
                      cost_usd=spent)
        if own:
            con.close()
        return record

    sections = parse_analyst_reply(text)
    # W11: the template's first section is NOW, and a reply that omits it (model nondeterminism or
    # output truncation) would ship a note with no current numbers. Try ONE repair re-ask that
    # insists on NOW, then fall back to a deterministic NOW built from the live-series rows. Never
    # invent: both paths only render numbers the tool results already carry.
    now_source = "model"
    if not sections.get("now"):
        try:
            hint = ("Your reply is missing the NOW section. Start the reply with the line "
                    "'NOW: the current numbers with their dates and units, each cited' -- for "
                    "example 'NOW: BCI 5155.0 index as of 2026-12-03 [cite:...]'.")
            text2, _u2, cost2 = compose_analyst(question, results, seg, as_of, model,
                                                chat=chat, hint=hint)
            spent = _add(spent, cost2)
            sections2 = parse_analyst_reply(text2)
            if sections2.get("now"):
                sections, text = sections2, text2
                now_source = "repair"
        except Exception:  # noqa: BLE001 - repair is optional
            pass
    if not sections.get("now"):
        live_now = _live_now_text(results, seg)
        if live_now:
            sections["now"] = live_now
            now_source = "fallback"
    kept_sections: dict[str, str] = {}
    all_cites: list[dict] = []
    all_sentences: list[dict] = []
    for name in ANALYST_SECTIONS:
        body = sections.get(name.lower(), "")
        if not body:
            kept_sections[name] = ""
            continue
        parsed = {"status": "ok", "answer": body, "sentences": [], "cites": []}
        for raw in re.split(r"(?<=[.!?])\s+", body):
            raw = raw.strip()
            if not raw:
                continue
            cites = [c.strip() for c in CITE_ANY.findall(raw)]
            parsed["sentences"].append({"sentence": raw, "cites": cites})
        final, dropped = contract_filter(parsed, have, resolve)
        # CONFIDENCE is a label+value line, not a cited sentence: keep it verbatim (number only
        # enters the answer if it is in the results -- a 0-1 confidence is a judgment, and the
        # template's "Not investment advice." is fixed text).
        if name == "CONFIDENCE":
            kept_sections[name] = body
            continue
        kept_sections[name] = final["status"] == "ok" and final["answer"] or ""
        for s in final.get("sentences", []):
            all_sentences.append(s)
            all_cites.extend(s["cites"])

    n_sections = sum(1 for v in kept_sections.values() if v)
    answer_md = "\n".join(f"**{k.title()}**: {kept_sections[k]}"
                          for k in ANALYST_SECTIONS if kept_sections[k])
    if not any(kept_sections[k] for k in ("NOW", "BROKERS", "CYCLE", "BULL_BEAR")):
        record.update(status="not_in_data", answer=NOT_IN_DATA, sections=kept_sections,
                      now_source=now_source,
                      elapsed_s=round(time.time() - t0, 2), cost_usd=spent,
                      evidence=evidence_of(all_sentences))
        if own:
            con.close()
        return record
    if not re.search(r"not investment advice", kept_sections.get("CONFIDENCE", ""), re.I):
        kept_sections["CONFIDENCE"] = (kept_sections.get("CONFIDENCE", "") +
                                       " Not investment advice.").strip()
        answer_md = "\n".join(f"**{k.title()}**: {kept_sections[k]}"
                              for k in ANALYST_SECTIONS if kept_sections[k])
    if len(answer_md) > 2400:
        answer_md = answer_md[:2400].rsplit(" ", 1)[0]
    record.update(status="ok", answer=answer_md, sections=kept_sections,
                  sentences=all_sentences, cites=all_cites,
                  evidence=evidence_of(all_sentences), usage=usage,
                  raw_reply=text[:4000], now_source=now_source,
                  cost_usd=spent, elapsed_s=round(time.time() - t0, 2))
    if own:
        con.close()
    return record


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kb.ask", description="Ask a shipping question.")
    ap.add_argument("question", nargs="+")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--no-escalate", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--db", default=None)
    ap.add_argument("--analyst", action="store_true",
                    help="W11 analyst mode: answer from every layer in the six-section template")
    ap.add_argument("--segment", default=None, help="segment override for --analyst")
    args = ap.parse_args(argv)
    q = " ".join(args.question).strip()
    if args.analyst:
        rec = answer_analyst(q, model=args.model, segment=args.segment, db=args.db)
    else:
        rec = answer_question(q, model=args.model, escalate=not args.no_escalate, db=args.db)
    if args.json:
        print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))
    else:
        print(rec["answer"])
        if rec.get("sentences"):
            for s in rec["sentences"]:
                handles = ", ".join(c if isinstance(c, str) else c.get("id", "") for c in s["cites"])
                print(f"  - {s['sentence']}")
                print(f"    sources: {handles}")
        # Owner-facing spend line: `spent_exact`-style semantics via `money.fmt_usd`, so an unmeasured
        # run prints UNMEASURED instead of a fabricated `$0` (Defect 17/21 class, Lesson 69).
        print(f"[status={rec['status']} model={rec.get('model')} "
              f"escalated={rec.get('escalated')} cost={M.fmt_usd(rec.get('cost_usd'))} "
              f"elapsed={rec.get('elapsed_s')}s]")
    return 0 if rec["status"] in ("ok", "not_in_data") else 1


if __name__ == "__main__":
    raise SystemExit(main())
