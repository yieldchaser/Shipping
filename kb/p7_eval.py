"""P7 evaluation (§12) — scores the gold Q&A set end to end.

Design note (D16/D17):
- Metrics are computed by code, never by a model: exact-match on gold answer numbers
  (unit/tolerance aware), refusal on unanswerable items, recall@20 by document id,
  multi-hop F1 over the required components of type-c answers.
- Faithfulness is the only judged metric: a judge from a different model family
  than the extractor (Google `Gemma-4-31B-IT` on AMD Token Lab, family gemma;
  owner amendment 2026-11-15 replaced the NIM free tier, fallback `Qwen3.8-27B`)
  returns a supported fraction per answer from the cited evidence text;
  faithfulness = mean supported.
- Every question runs the real `ask.answer_question` pipeline (planner -> tools ->
  composer -> answer contract) so the numbers reflect what P7 will ship.
- Costs are summed from the pipeline's own `cost_usd`; free ultrafast calls cost 0.
- Subsets can be skipped (--no-search, --no-judge) for smoke runs; a skipped metric
  is reported with a null value and never counted as a gate pass.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from datetime import date
from hashlib import sha256
from pathlib import Path

KB_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(KB_DIR))

import ask as A  # noqa: E402
import gates as G  # noqa: E402
import llm_runner as LR  # noqa: E402
import money as M  # noqa: E402
import tools as T  # noqa: E402

ROOT = KB_DIR.parent
PHASE = "P7"
GOLD = ROOT / "kb" / "state" / "gold" / "gold_set.json"
OUT = ROOT / "kb" / "state" / "p7"
REPORTS = ROOT / "kb" / "reports"
JUDGE_MODEL = "Gemma-4-31B-IT"       # owner amendment 2026-11-15 (replaces NIM free tier)
JUDGE_FALLBACK_MODEL = "Qwen3.8-27B"
EXACT_TYPES = ("a_single_number", "b_window_aggregate", "e_sec_section", "g_as_known_on_date")
# The five §12 metric arms, under their FROZEN names (`kb/gates.yaml` P7). The instrument used to
# carry a private `TARGETS` dict with *different* key names (`exact_a_b_e_g`, `recall_at_20`,
# `refusal`): the frozen file could have been edited without moving a single verdict, and the report
# the owner reviews did not speak the language of the gate it claimed to enforce (Defect 40 family).
METRIC_KEYS = ("exact_match_numeric", "retrieval_recall_at_20", "multihop_f1",
               "refusal_gap_accuracy", "faithfulness")
# The thresholds are READ from the frozen `kb/gates.yaml` P7 block (Defect 40). A key that cannot be
# read stays `None` here, so the gate table renders `n/a` and the arm FAILS closed -- the instrument
# can never quietly grade against a target it invented.
TARGETS = {k: G.threshold(PHASE, k) for k in METRIC_KEYS}
QA_COUNT_KEY = "qa_gold_questions"
JUDGE_SAMPLE = 60
RECALL_K = 20
MAX_EVIDENCE = 3
EVIDENCE_CHARS = 500
# Defect 52: `evaluate` used to keep all 250 paid answers in RAM and serialise only from `main`
# *after* it returned. Two full runs (one `TypeError` at the multihop limb, one host DNS loss during
# the judge phase) therefore spent ~$4.9 and left NO artefact of any kind -- there is no answer cache
# (`ask._resolver` caches citation handles only), so the answers cannot be replayed for free. This
# journal is the durability fix: each paid answer and each paid judgment lands on disk as it is made,
# keyed by item position and fingerprinted to the exact question set + route, so an interrupted run
# resumes the untouched remainder instead of re-buying what it already paid for.
JOURNAL = OUT / "eval_journal.json"

JUDGE_PROMPT = """You are an auditor. Decide how much of the ANSWER is supported by the EVIDENCE.

Rules:
- Only facts stated in the EVIDENCE count as supported. External world knowledge does not.
- Numbers must appear (same unit or a stated, correct conversion) in the EVIDENCE to be supported.
- A sentence that only states a computed indicator or a labelled judgment is supported when the
  numbers it uses appear in the EVIDENCE.
- Return one JSON object: {"supported": <fraction 0.0-1.0 of answer sentences supported>,
  "unsupported": ["short quote", ...], "notes": "one line"}
- Strict, no rounding up. Empty answer -> {"supported": 0.0}."""


def seed_for(phase: str) -> int:
    return int(sha256(f"{phase}|kb-gates-v1".encode("utf-8")).hexdigest()[:8], 16)


def judge_family(model: str, judge: str) -> tuple[str | None, bool | None]:
    """(judge family, does it differ from the answering model's family) — or (None, None).

    Defect 16: §12.3 requires the faithfulness judge to come from another model family, and the
    instrument only *said* so in prose — nothing computed it, so a same-family judge could have
    graded the whole arm and the report would still have claimed a cross-family check. The rule
    itself is single-sourced in `p4c_audit.model_family`/`judge_family_ok` (the P4c extraction
    judge), imported lazily so this module does not pay its import cost unless judging happens.
    An unreadable route is UNMEASURED (`None`), never a silent PASS.
    """
    try:
        import p4c_audit as PA  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return None, None
    try:
        return PA.model_family(judge), bool(PA.judge_family_ok(judge, model))
    except Exception:  # noqa: BLE001
        return None, None


# --------------------------------------------------------------------------- gold
def load_gold(path: Path | str = GOLD) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data.get("items") if isinstance(data, dict) else data
    return list(items or [])


def item_type(it: dict) -> str:
    return str(it.get("type") or "")


def answer_dict(it: dict) -> dict:
    ans = it.get("answer")
    return ans if isinstance(ans, dict) else {}


def gold_numbers(it: dict) -> list[float]:
    """Every number the gold answer requires (a/b/d/f/g shapes).

    Defect 28: this read used `isinstance(v, (int, float))`, which admits `inf`. The fabrication is in
    the tolerance floor: `numbers_match` computes `lim = max(tol, abs(expected) * 1e-6)`, and
    `abs(inf) * 1e-6` is `inf`, so `lim` became `inf` and `abs(n - inf) <= inf` held for **every**
    candidate number. A gold item authored with an overflowing cell therefore graded `True` against any
    answer text at all, inflating the §12 `exact_a_b_e_g` arm; the same class of read let
    `n_docs: true`/`inf` grant a multihop component for free. `M.as_float` is the one finite-value
    rule: anything it rejects is dropped here, so the item falls through to the authored text (or
    grades as ungradable) rather than being graded against a fabricated expectation.
    """
    ans = answer_dict(it)
    out: list[float] = []
    for key in ("value", "first", "last", "pct_change", "price"):
        f = M.as_float(ans.get(key))
        if f is not None:
            out.append(f)
    if not out:
        out = gold_numbers_from_text(it.get("answer_text") or "")
    return out


NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def gold_numbers_from_text(text: str) -> list[float]:
    """Numbers found in an authored answer string. Same finite rule as `gold_numbers`: a token that
    overflows to `inf` (`float("1" + "0"*400)`) is a broken read, not a requirement."""
    out = []
    for tok in NUM.findall(text or ""):
        try:
            raw = float(tok.replace(",", ""))
        except ValueError:
            continue
        f = M.as_float(raw)   # `raw` is already a float: this is the finite-value rule, not a cast
        if f is not None:
            out.append(f)
    return out


def tolerance_of(it: dict) -> float | None:
    """The gold item's *authored* tolerance, or `None` when it does not carry one.

    Absent and unreadable are different states, and this is the read that keeps them apart. An item
    type whose authoring convention is exact match legitimately has no `tolerance` key at all (all 35
    live `c_multihop_entity` items), so `None` here means "the type declares the semantics", not "the
    read failed". A tolerance that is *present* but not a real finite number (`true`, `"0.01"`, NaN,
    inf) is a broken read - `M.as_float` collapses those to `None` too, and `tolerance_or_exact`
    refuses them rather than silently grading exact. `isinstance(tol, (int, float))` used to accept
    `true` and returned `0.0` for both cases, i.e. it invented a strict tolerance whenever the read
    failed (Defect 17 class on the grading path).
    """
    return M.as_float(answer_dict(it).get("tolerance"))


def tolerance_or_exact(it: dict) -> float:
    """The tolerance to grade with, or the exact-match floor `0.0` when the item declares none.

    Raises `ValueError` for a tolerance that is present but unreadable: that is a corrupt gold item,
    and grading it by exact match would deflate the §12 gate using an invented number.
    """
    ans = answer_dict(it)
    raw = ans.get("tolerance")
    if raw is None:
        return 0.0
    tol = M.as_float(raw)
    if tol is None:
        raise ValueError(f"gold item {it.get('id')!r} has an unreadable tolerance: {raw!r}")
    return tol


def numbers_match(expected: float, tol: float, found: list[float]) -> bool:
    lim = max(float(tol), abs(expected) * 1e-6)
    return any(abs(n - expected) <= lim for n in found)


def unit_of(it: dict) -> str:
    return str(answer_dict(it).get("unit") or "")


# --------------------------------------------------------------------------- metrics
def score_exact(it: dict, rec: dict) -> bool | None:
    """True/False, or None when the item cannot be graded by this metric."""
    t = item_type(it)
    if t not in EXACT_TYPES:
        return None
    if rec.get("status") != "ok":
        return False
    text = rec.get("answer") or ""
    if t == "e_sec_section":
        ans = answer_dict(it)
        term = str(ans.get("term") or ans.get("heading") or "").strip().lower()
        return bool(term) and term in text.lower()
    exp = gold_numbers(it)
    if not exp:
        return None
    found = [f for f in (M.as_float(x) for x in A.numbers_in(A.strip_cites(text))) if f is not None]
    tol = tolerance_or_exact(it)
    return all(numbers_match(v, tol, found) for v in exp)


MH_COMPONENTS = ("price", "publishers", "n_docs", "used_by_d", "date")
NUMERIC_COMPONENTS = ("price", "n_docs")


def component_terms(value) -> list[str]:
    """The literal strings a text component can be *found* by — or `[]` when it is unreadable.

    Defect 51: `used_by_d` is one key with two producers and two meanings.
    `p7_discovery.gold_from_link` writes it as a BRIDGE's shared entity id (a string, a real text
    expectation); `gold_set.build_d` writes the *bookkeeping* boolean `True` onto the
    `c_multihop_entity` item it consumed, whose answer carries no entity text at all. The grader
    iterated the value directly, so the 25 bookkeeping items raised
    `TypeError: 'bool' object is not iterable` and killed the whole §12 eval mid-run. A bool is not a
    text expectation -- `str(True)` would search the answer for "true", which is the Defect 28 rule
    (present but unreadable must not count as required).

    `publishers` goes through the same rule for the mirror-image reason: an authored bare string used
    to be iterated **character by character**, so `"b" in low` made almost any answer claim the
    `publishers` slot and inflated the precision denominator. A string is one term, a list is many.
    """
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return []


def multihop_components(it: dict) -> set[str]:
    """Which multihop components the gold item *requires*.

    Defect 28: presence used to be the only test, so a `n_docs`/`price` that is present but unreadable
    (`true`, `"5"`, `inf`) counted as a required component while the same value could never be
    *found*, deflating the §12 `multihop_f1` arm with a fabricated requirement. The numeric members
    go through `M.as_float`; the text members go through `component_terms`, so a value that cannot be
    read as text is likewise never required (Defect 51: `used_by_d: True`).
    """
    ans = answer_dict(it)
    out = {k for k in MH_COMPONENTS if k not in NUMERIC_COMPONENTS
           and component_terms(ans.get(k))}
    for k in NUMERIC_COMPONENTS:
        if M.as_float(ans.get(k)) is not None:
            out.add(k)
    return out


def found_components(it: dict, rec: dict) -> set[str]:
    text = A.strip_cites(rec.get("answer") or "")
    low = text.lower()
    found_nums = [f for f in (M.as_float(x) for x in A.numbers_in(text)) if f is not None]
    ans = answer_dict(it)
    out: set[str] = set()
    price = M.as_float(ans.get("price"))
    if price is not None and numbers_match(price, tolerance_or_exact(it), found_nums):
        out.add("price")
    pubs = component_terms(ans.get("publishers"))
    if pubs and any(p.lower() in low for p in pubs):
        out.add("publishers")
    n_docs = M.as_float(ans.get("n_docs"))
    if n_docs is not None and numbers_match(n_docs, 0.0, found_nums):
        out.add("n_docs")
    used = component_terms(ans.get("used_by_d"))
    if used and any(u.lower() in low for u in used):
        out.add("used_by_d")
    if ans.get("date") and str(ans["date"]).lower()[:10] in low:
        out.add("date")
    return out


def claimed_components(it: dict, rec: dict) -> set[str]:
    """Which component slots the answer *attempts* to fill — the precision denominator.

    Defect 8 needs a real denominator. Charging every `MH_COMPONENTS` member would penalise a correct
    answer to a question that only asked for two of them; using `len(got)` (the old code) is
    identically 1.0. The honest set is "slots the answer reached for": a numeric slot counts as
    attempted when the answer states any number at all (`price` 17.6 answering with 99 is a wrong
    attempt), the text slots count when the item's own value for them appears.
    """
    text = A.strip_cites(rec.get("answer") or "")
    low = text.lower()
    nums = [f for f in (M.as_float(x) for x in A.numbers_in(text)) if f is not None]
    ans = answer_dict(it)
    out: set[str] = set()
    if nums and M.as_float(ans.get("price")) is not None:
        out.add("price")
    if nums and M.as_float(ans.get("n_docs")) is not None:
        out.add("n_docs")
    pubs = component_terms(ans.get("publishers"))
    if pubs and any(p.lower() in low for p in pubs):
        out.add("publishers")
    used = component_terms(ans.get("used_by_d"))
    if used and any(u.lower() in low for u in used):
        out.add("used_by_d")
    if ans.get("date") and str(ans["date"]).lower()[:10] in low:
        out.add("date")
    return out


def multihop_f1(it: dict, rec: dict) -> float | None:
    gold = multihop_components(it)
    if not gold:
        return None
    if rec.get("status") != "ok":
        return 0.0
    got = found_components(it, rec) & gold
    if not got:
        return 0.0
    # Defect 8: precision used to be `len(got) / max(1, len(got))` -- identically 1.0, so the F1
    # collapsed to recall and a half-answered multi-hop question scored as well as a complete one.
    # Precision must charge the slots the answer reached for but got wrong.
    claimed = claimed_components(it, rec)
    prec = len(got) / max(1, len(claimed))
    rec_ = len(got) / len(gold)
    return round(2 * prec * rec_ / (prec + rec_), 4)


def score_refusal(it: dict, rec: dict) -> bool | None:
    if item_type(it) != "h_unanswerable":
        return None
    # Defect 7: `model_error` used to score as a correct refusal. An infrastructure failure is not an
    # answer that says "not in the data" -- crediting it inflated gap accuracy on exactly the type (h)
    # questions the arm exists to measure. Only a genuine `not_in_data` status counts.
    if rec.get("status") == "model_error" or rec.get("error"):
        return False
    if rec.get("status") == "not_in_data":
        return True
    text = (rec.get("answer") or "").strip()
    return text == A.NOT_IN_DATA or text.startswith(A.NOT_IN_DATA)


def gold_doc_ids(it: dict) -> set[str]:
    out = set()
    for src in it.get("sources") or []:
        if isinstance(src, dict) and src.get("doc_id"):
            out.add(str(src["doc_id"]))
    return out


def recall_hit(it: dict, con, k: int = RECALL_K) -> bool | None:
    docs = gold_doc_ids(it)
    if not docs:
        return None
    try:
        res = T.search(it.get("question") or "", k=k, con=con)
    except Exception:  # noqa: BLE001 - retrieval unavailable in smoke runs
        return None
    got = {str(r.get("doc_id")) for r in res.get("results", [])}
    return bool(got & docs)


# --------------------------------------------------------------------------- faithfulness
def cite_evidence(rec: dict) -> str:
    chunks: list[str] = []
    for snippet in rec.get("evidence") or []:
        if snippet:
            chunks.append(str(snippet)[:EVIDENCE_CHARS])
    for s in (rec.get("sentences") or [])[:MAX_EVIDENCE]:
        q = s.get("quote") if isinstance(s, dict) else None
        if q:
            chunks.append(str(q)[:EVIDENCE_CHARS])
    return "\n---\n".join(chunks[:MAX_EVIDENCE])


def judge_faithful(rec: dict, chat=None) -> float | None:
    """Faithfulness score only. See `judge_faithful_cost` to also capture the judge's spend.

    `None` means the judge could not grade the answer (it raised, or its reply was not a JSON
    verdict). `0.0` means it graded the answer and found nothing supported. Defect 21: conflating
    those two let a judge outage enter `faith_scores` as an unfaithful answer.
    """
    return judge_faithful_cost(rec, chat=chat)[0]


def judge_faithful_cost(rec: dict, chat=None) -> tuple[float | None, float | None]:
    """Judge one answer's faithfulness. Returns `(score, cost_usd)`.

    The cost is returned rather than discarded: `evaluate` used to sum only the per-record
    *answer* costs, so a judged run reported a `money_spent_usd` that excluded every judge
    call — the same class as Defect 15b (a paid phase invisible to its own report). The
    ledger stays authoritative; this keeps the report consistent with it.

    Defect 21 (P7 twin of `p6_summary.judge_node`): a judge that never answered used to return a
    **graded** `0.0`, indistinguishable from "the answer is unsupported" once `faith_scores` reaches
    `_mean` and `metrics["faithfulness"]` is compared with the §12 target of 0.95. The outage then
    surfaced only as a low faithfulness rate — misreported as unfaithfulness. An ungraded answer
    now yields `None` and is counted apart from the graded rows. One deliberate exception: a record
    with no evidence is a *measured* 0.0 (nothing is cited, so nothing in the answer can be
    supported) — a real domain zero, not a failed read, and it costs nothing because no call is made.
    """
    chat = chat or A._chat
    evidence = cite_evidence(rec)
    if not evidence:
        return 0.0, 0.0
    user = (f"QUESTION: {rec.get('question', '')}\n\n"
            f"ANSWER: {rec.get('answer', '')}\n\nEVIDENCE:\n{evidence}\n\nReturn JSON only.")
    cost: float | None = 0.0
    try:
        text, _usage, spent = chat(JUDGE_MODEL, [{"role": "system", "content": JUDGE_PROMPT},
                                                 {"role": "user", "content": user}], 400)
        cost = None if (cost is None or spent is None) else cost + float(spent)
        if not text and JUDGE_FALLBACK_MODEL:
            text, _usage, spent = chat(JUDGE_FALLBACK_MODEL,
                                       [{"role": "system", "content": JUDGE_PROMPT},
                                        {"role": "user", "content": user}], 400)
            cost = None if (cost is None or spent is None) else cost + float(spent)
    except Exception as exc:  # noqa: BLE001 - an unreadable judge is ungraded, never a graded 0.0
        rec["judge_error"] = f"{type(exc).__name__}: {exc}"
        return None, cost
    # Defect 21 (second face): `LR.parse_json_object` never raises -- unparseable text comes back as
    # `{}`. So `.get("supported", 0.0)` turned "the judge did not answer" into a GRADED 0.0, and the
    # `except (ValueError, TypeError)` clause below could never fire for the common case. The key
    # must actually be present for the answer to count as graded.
    payload = LR.parse_json_object(text)
    if "supported" not in payload:
        rec["judge_error"] = "bad_score:missing 'supported'"
        return None, cost
    val = payload["supported"]
    # Defect 22: the key being present is not enough if its value is off the prompt-declared scale.
    # `max(0.0, min(1.0, val))` coerced `{"supported": 3}` into a perfect 1.0 and `nan` into 1.0
    # (`min(1.0, nan)` is 1.0), i.e. a fabricated maximum on the `faithfulness >= 0.95` path.
    score = M.unit_score(val)
    if score is None:
        rec["judge_error"] = f"bad_score:{val!r}"
        return None, cost
    return score, cost


# --------------------------------------------------------------------------- run
def _mean(xs: list[float]) -> float | None:
    """Mean of the readable members; `None` when none are readable.

    Defect 35 (P7 eval twin of Defect 34): this used to be `round(sum(xs)/len(xs), 4)`, with the only
    filter at the call sites. A `True` in the list (an `int` subclass, so `sum` takes it as 1) or an
    unreadable `inf` (`float("1" + "0"*400)` overflows, its own `numbers_match` tolerance is
    `0.005 * abs(inf)`) could carry `metrics["multihop_f1"]`/`["faithfulness"]` past its §12 target.
    Every member now goes through the one shared read, `money.as_float`; an unreadable member is
    dropped from the mean instead of being counted (Defect 17/22/34 class).
    """
    vals = [f for f in (M.as_float(v) for v in xs) if f is not None]
    return round(sum(vals) / len(vals), 4) if vals else None


def _ratio(flags: list[bool]) -> float | None:
    """Hit rate over the *readable* flags; `None` when no flag is readable.

    A flag is an answer to a yes/no question about one item, so only a real `bool` counts. A string
    (`"false"` is truthy) or a numeric stand-in would otherwise be counted as a hit, and an unreadable
    entry would silently inflate the denominator with no way to see it.
    """
    flags = [f for f in flags if isinstance(f, bool)]
    return round(sum(1 for f in flags if f) / len(flags), 4) if flags else None


def _r(v) -> str:
    """Render a value that must be a readable number, or `n/a` when it is not."""
    return "n/a" if M.as_float(v) is None else str(v)


def _json_safe(obj):
    """Recursively replace non-finite floats so `json.dumps` never writes `Infinity`/`NaN`."""
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, float) and M.as_float(obj) is None:
        return None
    return obj


def _journal_fingerprint(items: list[dict], model: str, judge_sample: int,
                         with_search: bool, with_judge: bool, seed: int) -> str:
    """Identify the exact question set + route a journal belongs to.

    A journal that does not match the current run must never be resumed: replaying a paid answer
    against a different question would decorate the report with a fact nobody bought. The fingerprint
    is content-addressed (ids, question text, model, sample size, arms, seed), so an edited gold set,
    a changed subset, or a changed route invalidates it automatically.
    """
    blob = json.dumps({"ids": [it.get("id") for it in items],
                       "questions": [it.get("question") for it in items],
                       "model": model, "judge_sample": judge_sample,
                       "with_search": with_search, "with_judge": with_judge, "seed": seed},
                      sort_keys=True, default=str)
    return sha256(blob.encode("utf-8")).hexdigest()


def _journal_read(path: Path, fingerprint: str) -> dict:
    """Answers/judgments already paid for under `fingerprint`; empty maps on anything unusable.

    A corrupt or foreign journal is discarded, never merged: partial data silently folded into a
    fresh run would misreport coverage. Reading is best-effort -- the journal exists to make a crash
    survivable, so failing to read it must not itself kill the run.
    """
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"answers": {}, "judgments": {}}
    if not isinstance(blob, dict) or blob.get("fingerprint") != fingerprint:
        return {"answers": {}, "judgments": {}}
    answers, judgments = blob.get("answers"), blob.get("judgments")
    return {"answers": answers if isinstance(answers, dict) else {},
            "judgments": judgments if isinstance(judgments, dict) else {}}


def _journal_write(path: Path, fingerprint: str, answers: dict, judgments: dict) -> None:
    """Persist paid work atomically. A journal write must never be able to fail the run."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps({"fingerprint": fingerprint, "answers": answers,
                                   "judgments": judgments}, default=str), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def build_report(items: list[dict], records: list[dict], recall_flags: list[bool],
                 mh_scores: list[float], faith_scores: list[float],
                 faith_ungraded: list[str] | None = None) -> dict:
    """Assemble the §12 metric/gate report. `faith_scores` holds GRADED rows only.

    Defect 21 (P7 twin): `faith_scores` used to absorb a judge outage as a graded 0.0. Ungraded
    rows are now passed in `faith_ungraded` and block the faithfulness gate exactly like
    `p6_summary.build_report` blocks P6 on `ungraded != 0` — a judge outage fails its own gate
    instead of masquerading as unfaithfulness.
    """
    ungraded = list(faith_ungraded or [])
    exact = [score_exact(it, rec) for it, rec in zip(items, records)]
    exact = [e for e in exact if e is not None]
    refusals = [score_refusal(it, rec) for it, rec in zip(items, records)]
    refusals = [r for r in refusals if r is not None]
    metrics = {
        "exact_match_numeric": _ratio(exact),
        "retrieval_recall_at_20": _ratio(recall_flags),
        "multihop_f1": _mean(mh_scores),
        "refusal_gap_accuracy": _ratio(refusals),
        "faithfulness": _mean(faith_scores),
    }
    gates = {}
    for key in METRIC_KEYS:
        target = TARGETS.get(key)
        value = metrics.get(key)
        if key == "faithfulness" and ungraded:
            # Ungraded rows are not a metric value: the gate cannot pass on the rows the judge did
            # answer while an outage hides in the rest.
            gates[key] = {"value": value, "target": target, "pass": False,
                          "ungraded": len(ungraded), "ungraded_errors": sorted(set(ungraded))}
            continue
        # An unreadable target (or value) is UNMEASURED: the gate cannot pass on a threshold the
        # frozen file did not supply, and `value >= None` would otherwise raise out of the pass.
        gates[key] = {"value": value, "target": target,
                      "pass": None if (value is None or target is None) else value >= target}
    # Defect 40: the frozen P7 block also fixes HOW MANY gold questions the §12 estimate must rest on
    # (`qa_gold_questions: 250`). The instrument never read it, so a 4-item smoke run could have been
    # graded and presented beside a 250-question claim. It is reported as its own arm (not folded into
    # `gates`, which the five §12 metric arms own) and `p7_report.check_eval` enforces it on the
    # artefact; an unreadable threshold stays `None` and cannot pass.
    qa_target = G.count_threshold(PHASE, QA_COUNT_KEY)
    question_count = {"value": len(items), "target": qa_target,
                      "pass": None if qa_target is None else len(items) >= qa_target}
    return {"phase": PHASE, "metrics": metrics, "gates": gates, "question_count": question_count,
            "counts": {"items": len(items), "exact_graded": len(exact),
                       "recall_graded": len(recall_flags), "refusal_graded": len(refusals),
                       "multihop_graded": len(mh_scores), "faithfulness_graded": len(faith_scores),
                       "faithfulness_ungraded": len(ungraded)}}


def evaluate(items: list[dict], con=None, chat=None, judge_chat=None, limit: int = 0,
             judge_sample: int = JUDGE_SAMPLE, with_search: bool = True,
             with_judge: bool = True, model: str = A.DEFAULT_MODEL,
             seed: int | None = None, journal: Path | None = None,
             resume: bool = True) -> dict:
    """Score the gold set. `journal` (Defect 52) makes the run crash-resumable.

    When a `journal` path is given, every paid answer and every paid judgment is written to it before
    the next call is made, fingerprinted to this exact question set + route. A resumed run replays
    the paid work instead of re-buying it. `journal=None` (the default, and how the unit tests call
    this) keeps the original pure behaviour with no disk side effects.
    """
    t0 = time.time()
    if limit:
        items = items[:limit]
    own = con is None
    con = con or T.connect()
    seed = seed_for(PHASE) if seed is None else seed
    fingerprint = None if journal is None else _journal_fingerprint(
        items, model, judge_sample, with_search, with_judge, seed)
    paid_answers = paid_judgments = {}
    if fingerprint is not None:
        blob = _journal_read(journal, fingerprint) if resume else {"answers": {}, "judgments": {}}
        paid_answers, paid_judgments = blob["answers"], blob["judgments"]
    try:
        records, mh, recall_flags = [], [], []
        resumed_answers = 0
        for idx, it in enumerate(items):
            key = f"{idx}:{it.get('id')}"
            rec = paid_answers.get(key) if isinstance(paid_answers.get(key), dict) else None
            if rec is not None:
                resumed_answers += 1
            else:
                try:
                    rec = A.answer_question(it.get("question") or "", model=model, con=con, chat=chat)
                except Exception as exc:  # noqa: BLE001 - one bad item must not kill the run
                    rec = {"question": it.get("question"), "status": "model_error",
                           "answer": A.NOT_IN_DATA, "error": f"{type(exc).__name__}: {exc}"}
                rec["item_id"] = it.get("id")
                rec["type"] = item_type(it)
                # Journal immediately: a paid answer must survive a later crash. But ONLY a final
                # answer is durable. `model_error` means the paid call failed (run 2 lost 18 answers
                # to a transient `getaddrinfo` outage); freezing that into the journal would turn a
                # recoverable transport failure into a permanent defect in the artefact and make the
                # retry ladder's work un-doable. Failed calls stay un-journaled and are re-bought on
                # the resumed pass, which is the whole point of resuming after an outage.
                if fingerprint is not None and rec.get("status") != "model_error":
                    paid_answers[key] = rec
                    _journal_write(journal, fingerprint, paid_answers, paid_judgments)
            records.append(rec)
            f1 = multihop_f1(it, rec)
            if f1 is not None:
                mh.append(f1)
            if with_search:
                hit = recall_hit(it, con)
                if hit is not None:
                    recall_flags.append(hit)

        faith_scores: list[float] = []
        faith_ungraded: list[str] = []
        # `0.0` = no paid judge call made yet (measured zero); a call that cannot be priced flips the
        # whole figure to `None` (UNMEASURED) instead of shrinking it (Defect 17/21 class).
        judge_cost: float | None = 0.0
        resumed_judgments = 0
        if with_judge:
            candidates = [(f"{idx}:{it.get('id')}", r)
                          for idx, (it, r) in enumerate(zip(items, records))
                          if r.get("status") == "ok"]
            rng = random.Random(seed)
            sample = rng.sample(candidates, min(judge_sample, len(candidates)))
            for key, r in sample:
                # Defect 52: a judgment already paid for is replayed, not re-bought. It carries the
                # cost it actually incurred, so the artefact's spend stays the true production cost.
                cached = paid_judgments.get(key)
                if isinstance(cached, dict) and "score" in cached:
                    r["faithfulness"] = cached["score"]
                    spent = cached.get("cost_usd")
                    resumed_judgments += 1
                else:
                    # Defect 52: the judge loop used to call this bare. `judge_faithful_cost` already
                    # traps its own chat failures, but it computes a score and touches the record
                    # after the call -- an unexpected fault there aborted `evaluate` and discarded
                    # every answer already paid for in this run. One unreadable judgment is an
                    # UNGRADED row (Defect 21), never a reason to lose the whole artefact.
                    try:
                        r["faithfulness"], spent = judge_faithful_cost(r, chat=judge_chat)
                    except Exception as exc:  # noqa: BLE001
                        r["faithfulness"], spent = None, 0.0
                        r["judge_error"] = f"{type(exc).__name__}: {exc}"
                    # Same rule as the answers: only a GRADED judgment is durable. A `None` is an
                    # ungraded judge outage (Defect 21); freezing it would make the outage permanent
                    # across resumes. It stays un-journaled and is re-judged on the resumed pass.
                    if fingerprint is not None and r["faithfulness"] is not None:
                        paid_judgments[key] = {"score": r["faithfulness"], "cost_usd": spent}
                        _journal_write(journal, fingerprint, paid_answers, paid_judgments)
                judge_cost = None if (judge_cost is None or spent is None) else judge_cost + spent
                # Defect 21: a None is an UNGRADED row (judge outage), never a graded zero. Keep it
                # out of the mean so the gate reports the outage instead of a low score.
                if r["faithfulness"] is None:
                    faith_ungraded.append(str(r.get("judge_error") or r.get("error")
                                              or "judge_did_not_grade"))
                else:
                    faith_scores.append(r["faithfulness"])
    finally:
        if own:
            try:
                con.close()
            except Exception:  # noqa: BLE001
                pass

    report = build_report(items, records, recall_flags, mh, faith_scores, faith_ungraded)
    # Tri-state: an unpriced answer or judge call makes the whole spend figure UNMEASURED, never a
    # total that omits the call it could not price (Defect 17/21 class on the answer-cost limb).
    paid: float | None = 0.0
    for r in records:
        c = r.get("cost_usd")
        paid = None if (paid is None or c is None) else paid + float(c)
    cost: float | None = None if (paid is None or judge_cost is None) else paid + judge_cost
    # Defect 16: compute the cross-family check §12.3 requires instead of asserting it in prose.
    judge_model = JUDGE_MODEL if with_judge else None
    j_family, j_differs = (None, None) if not with_judge else judge_family(model, JUDGE_MODEL)
    w_family, _ = judge_family(JUDGE_MODEL, model)  # same single-sourced rule, writer side only
    report.update({"sample_seed": seed, "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "wall_seconds": round(time.time() - t0, 1),
                   "money_spent_usd": None if cost is None else round(cost, 6),
                   "judge_cost_usd": None if judge_cost is None else round(judge_cost, 6),
                   "model": model, "judge_model": judge_model, "writer_family": w_family,
                   "judge_family": j_family, "judge_family_differs": j_differs,
                   "judged": len(faith_scores), "judged_ungraded": len(faith_ungraded),
                   "resumed_answers": resumed_answers, "resumed_judgments": resumed_judgments,
                   "with_search": with_search,
                   "items": [{k: r.get(k) for k in ("item_id", "type", "question", "status",
                                                     "answer", "model", "escalated", "cost_usd")}
                              for r in records]})
    # Defect 40: the count arm is part of the verdict. A run graded on fewer gold questions than the
    # frozen `qa_gold_questions` can PASS its metric arms and still not be the §12 result, so the
    # count has to reach `report["pass"]` -- otherwise the artefact says PASS and the reader never
    # sees the arm the gate file fixed.
    report["pass"] = bool(all(g["pass"] for g in report["gates"].values() if g["pass"] is not None)
                          and all(g["pass"] is True for g in report["gates"].values())
                          and report["question_count"]["pass"] is True)
    return report


def _md(report: dict) -> str:
    g = report["gates"]
    lines = ["# P7 eval — §12 gold-set scoring", "",
             f"- items: {_r(report['counts']['items'])} · wall: {_r(report['wall_seconds'])} s · "
             f"spend: {M.fmt_usd(report['money_spent_usd'])} "
             # Lesson 69: no default in a money renderer -- `.get('judge_cost_usd', 0.0)` printed a
             # fabricated $0.0000 if the key were ever absent. Missing now reads UNMEASURED.
             f"(judge {M.fmt_usd(report.get('judge_cost_usd'))})",
             f"- model: `{report['model']}` · judge: `{report['judge_model']}` · "
             f"judged: {_r(report['judged'])} graded"
             + (f" · {_r(report['judged_ungraded'])} UNGRADED" if report.get("judged_ungraded")
                else ""),
             f"- result: {'PASS' if report['pass'] else 'FAIL'}", "",
             "| metric | value | target | pass |", "|---|---|---|---|"]
    for k in METRIC_KEYS:
        v = g.get(k, {})
        # The target column comes from the frozen gate file (the same read `build_report` graded
        # against); an unreadable threshold renders `n/a` rather than a number the instrument guessed.
        target = v.get("target") if v.get("target") is not None else TARGETS.get(k)
        # Defect 35: the gate table used to render `v.get('pass')` -- the artefact's own stored
        # verdict -- and the raw value beside it. Re-derive the verdict from the guarded operand
        # (Defect 33's rule: a stored boolean is a read, not a result), keeping the one deliberate
        # exception: a faithfulness gate with ungraded judge rows can never pass on the rows the
        # judge did answer.
        val = M.as_float(v.get("value"))
        if val is None or target is None:
            verdict = "n/a"
        elif v.get("ungraded"):
            verdict = "NO"
        else:
            verdict = "yes" if val >= target else "NO"
        lines.append(f"| {k} | {_r(v.get('value'))} | {_r(target)} | {verdict} |")
    lines += ["", "## Graded counts", ""]
    qc = report.get("question_count") or {}
    lines += [f"- gold questions: {_r(qc.get('value'))} (frozen `qa_gold_questions` target "
              f"{_r(qc.get('target'))}) — "
              + ("PASS" if qc.get("pass") is True else ("n/a" if qc.get("pass") is None else "FAIL"))]
    lines += [f"- {k}: {_r(v)}" for k, v in report["counts"].items()]
    if (g.get("faithfulness") or {}).get("ungraded_errors"):
        lines += ["", "## Judge outages (ungraded, not scored)",
                  ""] + [f"- {e}" for e in g["faithfulness"]["ungraded_errors"]]
    lines += ["", "## Deviations", "",
              "- D16: exact match compares gold numbers (tolerance aware) against numbers in the answer.",
              "- D17: faithfulness is judged by a model from another family than the extractor "
              f"(`{JUDGE_MODEL}`, fallback `{JUDGE_FALLBACK_MODEL}`);",
              f"  measured cross-family check: `judge_family_differs = "
              f"{_r(report.get('judge_family_differs'))}` (judge family "
              f"`{report.get('judge_family')}` vs writer family `{report.get('writer_family')}`);",
              "  the judged sample is seeded and reproducible.",
              "- D40: every §12 target in this table is read from the frozen `kb/gates.yaml`; an "
              "unreadable one shows `n/a` and cannot pass.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="P7 §12 evaluation over the gold Q&A set")
    ap.add_argument("--gold", default=str(GOLD))
    ap.add_argument("--db", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--judge-sample", type=int, default=JUDGE_SAMPLE)
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--no-search", action="store_true")
    ap.add_argument("--model", default=A.DEFAULT_MODEL)
    ap.add_argument("--out", default=str(OUT / "eval.json"))
    ap.add_argument("--no-resume", action="store_true",
                    help="ignore any existing journal and buy every answer again")
    ap.add_argument("--report", action="store_true", help="write kb/reports/p7_eval.json/.md")
    args = ap.parse_args(argv)

    items = load_gold(args.gold)
    if not items:
        print("no gold items")
        return 2
    # Defect 52: the CLI runs journal by default, so an interrupted full run resumes instead of
    # re-buying ~250 paid answers. `--no-resume` starts clean; the journal is only removed once the
    # artefact has been written, so a crash between evaluate and write still resumes.
    journal = None if args.no_resume else OUT / "eval_journal.json"
    if journal is not None and Path(args.out).resolve() != (OUT / "eval.json").resolve():
        journal = Path(args.out).with_suffix(".journal.json")
    con = T.connect(args.db or T.KB_DB)
    try:
        report = evaluate(items, con=con, limit=args.limit, judge_sample=args.judge_sample,
                          with_search=not args.no_search, with_judge=not args.no_judge,
                          model=args.model, journal=journal, resume=not args.no_resume)
    finally:
        con.close()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(_json_safe(report), indent=1, default=str), encoding="utf-8")
    if args.report:
        REPORTS.mkdir(parents=True, exist_ok=True)
        (REPORTS / "p7_eval.json").write_text(json.dumps(_json_safe(report), indent=1, default=str),
                                              encoding="utf-8")
        (REPORTS / "p7_eval.md").write_text(_md(report), encoding="utf-8")
    # The artefact now exists, so the journal has done its job. Leaving it would silently pin a stale
    # answer set to this exact fingerprint and block a legitimate fresh run of the same gold set.
    if journal is not None and out.exists():
        try:
            journal.unlink()
        except OSError:
            pass
    for k in METRIC_KEYS:
        print(f"{k}: {_r(report['metrics'].get(k))} target {_r(TARGETS.get(k))}")
    qc = report.get("question_count") or {}
    print(f"{QA_COUNT_KEY}: {_r(qc.get('value'))} target {_r(qc.get('target'))} "
          + ("ok" if qc.get("pass") is True else ("n/a" if qc.get("pass") is None else "FAIL")))
    print("PASS" if report["pass"] else "FAIL", "->", out)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
