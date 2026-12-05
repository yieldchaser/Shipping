"""W11 eval: 40 market questions, analyst answers, rubric-graded (Gemma via AMD).

Owner directive 2026-12-05: full retrieval stack + dense on/off comparison + per-arm report.

Pipeline per question:
1. `ask.answer_analyst` produces the six-section cited answer (full-stack retrieval when
   W11_DENSE=1, dense-off when W11_DENSE=0).
2. Deterministic checks: every number in the answer traceable to tool results (the answer
   contract already enforces this in `answer_analyst` via `contract_filter`); count sections,
   cites, layers.
3. Rubric judge (Gemma-4-31B-IT via AMD, cross-family) scores each OK answer on:
   numbers_cited / numbers_dated / layers_used / all_sections / bull_bear / honest_confidence /
   not_investment_advice. Judge fallback: Qwen3.8-27B, then DeepSeek-V4-Flash (reported).

Checkpointing: results are written incrementally to `--ckpt` (JSONL, one item per line) after
each question, so an interrupted run resumes by skipping already-answered ids. Dense on and
dense off are two separate checkpoint files.

Outputs: `data/kb_site/ask_eval_w11.json` (the site-export artefact) and
`docs/W11_ASK_EVAL.md` (scores per dimension, failures listed honestly).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

KB_DIR = Path(__file__).resolve().parents[1]
ROOT = KB_DIR.parent
sys.path.insert(0, str(KB_DIR))
sys.path.insert(0, str(ROOT / "kb" / "eval"))

import ask as A  # noqa: E402
import llm_runner as LR  # noqa: E402
import money as M  # noqa: E402

QUESTIONS = ROOT / "kb" / "eval" / "w11_questions.json"
SITE_OUT = ROOT / "data" / "kb_site" / "ask_eval_w11.json"
REPORT = ROOT / "docs" / "W11_ASK_EVAL.md"

JUDGE_MODEL = "Gemma-4-31B-IT"
JUDGE_FALLBACKS = ("Qwen3.8-27B", "DeepSeek-V4-Flash")

W11_JUDGE_PROMPT = """You grade an analyst-mode answer from a maritime shipping research system.
The answer must have exactly these sections: NOW, BROKERS, CYCLE, BULL_BEAR, CHANGE, CONFIDENCE.
Rubric dimensions, each 0..1:
- numbers_cited: every factual number in the answer carries a [cite:...] handle.
- numbers_dated: the numbers are attached to their dates (as of YYYY-MM-DD or a week label).
- layers_used: the answer draws on at least 3 KB layers (live rates, broker sentiment,
  cycle/health, analogues, links, scorecard, library).
- all_sections: all six sections are present and non-empty.
- bull_bear: BULL_BEAR has both a bull case and a bear case, each grounded.
- honest_confidence: CONFIDENCE is a 0..1 value reflecting uncertainty (not 1.0 everywhere).
- not_investment_advice: the answer contains 'not investment advice'.
Return JSON only:
{"numbers_cited":0-1,"numbers_dated":0-1,"layers_used":0-1,"all_sections":0-1,
"bull_bear":0-1,"honest_confidence":0-1,"not_investment_advice":0-1,"score":0-1,"notes":"..."}"""


def judge_answer(question: str, answer: str, sections: dict, model: str = JUDGE_MODEL,
                 chat=None) -> tuple[dict, float | None]:
    """Grade one answer. Returns (verdict, cost_usd). Tries fallbacks on empty/bad JSON."""
    chat = chat or A._chat
    sec_txt = "\n".join(f"{k}: {v}" for k, v in (sections or {}).items() if v)
    user = (f"Question: {question}\n\nAnswer:\n{answer}\n\nSections:\n{sec_txt}\n\n" + W11_JUDGE_PROMPT)
    msgs = [{"role": "system", "content": W11_JUDGE_PROMPT},
            {"role": "user", "content": user}]
    spent: float | None = 0.0
    text = ""
    cost = None
    for m in (model,) + JUDGE_FALLBACKS:
        try:
            text, _u, c = chat(m, msgs, 400)
            cost = c
            if text and text.strip():
                spent = None if (spent is None or c is None) else spent + float(c)
                break
        except Exception:  # noqa: BLE001 - try next fallback
            continue
    return LR.parse_json_object(text), spent


RUBRIC_FIELDS = ("numbers_cited", "numbers_dated", "layers_used", "all_sections",
                 "bull_bear", "honest_confidence", "not_investment_advice")


def deterministic_checks(rec: dict) -> dict:
    """Checks that do not need a judge: sections, cites, layer coverage, number contract.

    `contract_ok` is True when the answer survived `answer_analyst`'s own number+citation
    contract (every number in a tool result, every sentence cited). `n_layers` counts the
    distinct layer sources in the answer's cites (site:sentiment, site:cycle, site:live, ...).
    """
    secs = rec.get("sections") or {}
    present = {k for k, v in secs.items() if v}
    cites = rec.get("cites") or []
    cite_str = json.dumps(cites, ensure_ascii=False)
    layers = set()
    # Cites are dicts `{"kind": "site", "id": "#live:data/...csv"}` or strings
    # `site:sentiment.json#...`. The layer is the file right after `site:` (strip a `#live`
    # marker so live-series rows count as one `live` layer).
    for m in re.findall(r"site:([A-Za-z0-9_.\-]+)", cite_str):
        layers.add(m)
    for m in re.findall(r"site:#live:", cite_str):
        layers.add("live")
    for c in cites:
        if isinstance(c, dict) and c.get("kind") == "site":
            cid = str(c.get("id") or "")
            if cid.startswith("#live"):
                layers.add("live")
            else:
                m = re.match(r"#?([A-Za-z0-9_.\-]+)", cid)
                if m:
                    layers.add(m.group(1))
    n_sent = len(rec.get("sentences") or [])
    numbers = A.numbers_in(rec.get("answer") or "")
    return {
        "sections_present": sorted(present),
        "n_sections": len(present),
        "n_cites": len(cites),
        "n_sentences": n_sent,
        "n_numbers": len(numbers),
        "n_layers": len(layers),
        "layers": sorted(layers),
        "contract_ok": rec.get("status") == "ok",
        "now_source": rec.get("now_source"),
        "escalated": rec.get("escalated", False),
    }


def run(questions_path: Path = QUESTIONS, dense: bool = True, ckpt: Path | None = None,
        limit: int | None = None, model: str = A.DEFAULT_MODEL, judge_model: str = JUDGE_MODEL,
        con=None, chat=None) -> dict:
    """Run the eval. Skips ids already present in the checkpoint file (resumable)."""
    os.environ["W11_DENSE"] = "1" if dense else "0"
    qs = json.loads(questions_path.read_text(encoding="utf-8"))["questions"]
    if limit:
        qs = qs[:limit]
    done: dict[str, dict] = {}
    if ckpt and ckpt.exists():
        for ln in ckpt.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                it = json.loads(ln)
                # Resume skips only FINISHED answers: transient failures (model_error, error,
                # not_in_data under a rate-limited ceiling) must be retried, not skipped forever.
                if it.get("status") == "ok" and it.get("judged"):
                    done[it["id"]] = it
            except Exception:  # noqa: BLE001 - skip corrupt line
                continue
    items = []
    t0 = time.time()
    spend: float | None = 0.0
    judge_cost: float | None = 0.0
    for q in qs:
        if q["id"] in done:
            it = dict(done[q["id"]])
            # Re-derive the layer/number checks from the stored answer+cites so a fix to
            # `deterministic_checks` (or a cite-handle change) applies to resumed items too.
            it.update(deterministic_checks({
                "sections": it.get("sections") or {}, "cites": it.get("cites") or [],
                "sentences": it.get("sentences") or [], "answer": it.get("answer") or "",
                "status": it.get("status"), "now_source": it.get("now_source"),
                "escalated": it.get("escalated", False)}))
            items.append(it)
            continue
        try:
            rec = A.answer_analyst(q["question"], segment=q["segment"], model=model, con=con)
        except Exception as exc:  # noqa: BLE001
            item = {**q, "status": "error", "error": f"{type(exc).__name__}: {exc}",
                    "judged": False, "score": None, "cost_usd": None}
            items.append(item)
            if ckpt:
                _ckpt_append(ckpt, item)
            continue
        c = rec.get("cost_usd")
        spend = None if (spend is None or c is None) else spend + float(c)
        item = {**q, "status": rec.get("status"), "model": rec.get("model"),
                "error": rec.get("error") or rec.get("escalation_error") or rec.get("judge_error"),
                "now_source": rec.get("now_source"), "cost_usd": c,
                "answer": rec.get("answer", ""),
                "cites": rec.get("cites") or [],
                "sentences": rec.get("sentences") or [],
                "sections": {k: v for k, v in (rec.get("sections") or {}).items()},
                "retrieval": rec.get("retrieval")}
        item.update(deterministic_checks(rec))
        # Pace between questions: the AMD pool has a shared model ceiling (config line 42), and
        # the eval makes ~4 LLM calls per question. A short pause lets the ceiling breathe instead
        # of burning the retry ladder on a 429 that another agent is causing right now.
        time.sleep(2.0)
        if rec.get("status") == "ok":
            try:
                verdict, jc = judge_answer(q["question"], rec.get("answer", ""),
                                           rec.get("sections"), model=judge_model, chat=chat)
                judge_cost = None if (judge_cost is None or jc is None) else judge_cost + jc
            except Exception as exc:  # noqa: BLE001
                verdict, jc = {}, None
                item["judge_error"] = f"{type(exc).__name__}: {exc}"
            item["judged"] = bool(verdict)
            for f in RUBRIC_FIELDS:
                item[f] = M.as_float(verdict.get(f))
            item["score"] = M.as_float(verdict.get("score"))
            item["judge_notes"] = str(verdict.get("notes", ""))[:300]
        else:
            item["judged"] = False
            item["score"] = None
        items.append(item)
        if ckpt:
            _ckpt_append(ckpt, item)
        print(f"[{len(items)}/{len(qs)}] {q['id']} {rec.get('status')} score={item.get('score')} "
              f"dense={int(dense)}", flush=True)
    return _report(items, dense=dense, spend=spend, judge_cost=judge_cost,
                   wall=round(time.time() - t0, 1), judge_model=judge_model)


def _ckpt_append(path: Path, item: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(item, default=str, ensure_ascii=False) + "\n")


def _mean(vals: list[float | None]) -> float | None:
    v = [x for x in vals if x is not None]
    return round(sum(v) / len(v), 4) if v else None


def _report(items: list[dict], dense: bool, spend: float | None, judge_cost: float | None,
            wall: float, judge_model: str) -> dict:
    graded = [i for i in items if i.get("judged") and i.get("score") is not None]
    ok = [i for i in items if i.get("status") == "ok"]
    n_sections_ok = sum(1 for i in ok if (i.get("n_sections") or 0) >= 6)
    n_contract = sum(1 for i in ok if i.get("contract_ok"))
    n_ll = sum(1 for i in ok if (i.get("n_layers") or 0) >= 3)
    counts = {
        "questions": len(items),
        "ok": len(ok),
        "graded": len(graded),
        "errors": sum(1 for i in items if i.get("status") == "error"),
        "not_in_data": sum(1 for i in items if i.get("status") == "not_in_data"),
        "n_sections_all6": n_sections_ok,
        "contract_ok": n_contract,
        "n_layers_ge3": n_ll,
        "ungraded_ok": len(ok) - len(graded),
        "judge_error": sum(1 for i in items if i.get("judge_error")),
    }
    per_arm: dict[str, int] = {}
    for i in ok:
        ab = ((i.get("retrieval") or {}).get("arm_breakdown")) or {}
        for k, v in ab.items():
            per_arm[k] = per_arm.get(k, 0) + int(v)
    report = {
        "dense": dense, "judge_model": judge_model,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "wall_seconds": wall,
        "money_spent_usd": None if spend is None else round(spend, 6),
        "judge_cost_usd": None if judge_cost is None else round(judge_cost, 6),
        "counts": counts,
        "mean_score": _mean([i.get("score") for i in graded]),
        "field_means": {f: _mean([i.get(f) for i in graded]) for f in RUBRIC_FIELDS},
        "per_arm": per_arm,
        "failures": [{"id": i.get("id"), "status": i.get("status"),
                      "error": i.get("error") or i.get("judge_error") or ""}
                     for i in items if i.get("status") != "ok" or not i.get("judged")],
        "items": items,
    }
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kb.eval.w11_eval")
    ap.add_argument("--dense", action="store_true", default=None)
    ap.add_argument("--no-dense", action="store_true", default=None)
    ap.add_argument("--ckpt", default=None, help="resumable JSONL checkpoint path")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--model", default=A.DEFAULT_MODEL)
    ap.add_argument("--judge", default=JUDGE_MODEL)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    dense = a.dense if a.dense is not None else (not a.no_dense)
    ckpt = Path(a.ckpt) if a.ckpt else None
    report = run(dense=dense, ckpt=ckpt, limit=a.limit, model=a.model, judge_model=a.judge)
    out = Path(a.out) if a.out else (SITE_OUT if dense else SITE_OUT.with_suffix(".nodense.json"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"dense": report["dense"], "counts": report["counts"],
                      "mean_score": report["mean_score"],
                      "field_means": report["field_means"],
                      "per_arm": report["per_arm"],
                      "money_spent_usd": report["money_spent_usd"],
                      "judge_cost_usd": report["judge_cost_usd"],
                      "wall_seconds": report["wall_seconds"]}, default=str))
    return 0 if counts_ok(report) else 1


def counts_ok(report: dict) -> bool:
    c = report.get("counts") or {}
    return c.get("questions", 0) >= 40 and c.get("ungraded_ok", 0) == 0


if __name__ == "__main__":
    raise SystemExit(main())
