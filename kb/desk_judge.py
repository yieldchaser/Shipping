"""W7 step 3 — LLM-judge the desk answers.

Rubric per answer (each 0-2, max 10):
  grounded        every number traceable to the key_numbers we shipped
  specific        concrete numbers/dates, not vague prose
  dated           a clear as-of is stated / implied
  answers_q       the prose actually answers the question asked
  no_hallucination no number in the prose that is absent from key_numbers

Judge model: glm-5.3 (family zhipu != deepseek drafter, so "do not grade your own
homework" holds). Gemma-4-31B-IT was the intended judge but is absent on the Enclave
shim after the 2026-12-05 migration.

Run:  python -m kb.desk_judge [--sample N] [--out FILE]
Writes kb/state/desk/judge.json and prints per-question scores + the weakest 5.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import llm_runner as LR  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DESK = ROOT / "data" / "kb_site" / "desk.json"
OUT = ROOT / "kb" / "state" / "desk" / "judge.json"
JUDGE_MODEL = "glm-5.3"

SYSTEM = (
    "You grade a shipping analyst's weekly desk note against a rubric. You are given the "
    "QUESTION, the ANSWER prose, and the list of KEY_NUMBERS the note claims to be based on. "
    "Score each dimension 0-2 (0=fail,1=partial,2=good):\n"
    "grounded: every number in the answer appears in KEY_NUMBERS; no unexplained figures.\n"
    "specific: uses concrete numbers/dates rather than vague language.\n"
    "dated: an as-of date or recency is clear.\n"
    "answers: the prose actually answers the question.\n"
    "nohall: no number in the prose is missing from KEY_NUMBERS.\n"
    'Reply as JSON: {"grounded":n,"specific":n,"dated":n,"answers":n,"nohall":n,'
    '"comment":"one sentence", "hallucinated":["numbers not in KEY_NUMBERS"]}.'
)
NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def _answer_numbers(text: str) -> list[float]:
    out = []
    for t in NUM.findall(text or ""):
        try:
            out.append(float(t.replace(",", "").rstrip(".")))
        except ValueError:
            pass
    return out


def _supported(v: float, pool: list[float]) -> bool:
    for h in pool:
        if abs(v - h) <= max(1e-9, 0.005 * abs(v), 0.5 if abs(v) >= 100 else 0.01):
            return True
    return False


def deterministic_halluc(answer_md: str, key_numbers: list[dict]) -> list[float]:
    pool = []
    for k in key_numbers:
        v = k.get("value")
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            vals = [float(v)]
        elif isinstance(v, str):
            vals = [float(x.replace(",", "")) for x in NUM.findall(v)]
        else:
            continue
        for x in vals:
            pool += [x, abs(x)]
            if x and abs(x) < 1:
                pool += [x * 100, abs(x) * 100]
    # structural tokens (1-2 digit ints) and bare years are not data claims (builder rule)
    bad = []
    for m in NUM.finditer(answer_md or ""):
        tok = m.group(0)
        try:
            v = float(tok.replace(",", "").rstrip("."))
        except ValueError:
            continue
        if "." not in tok and abs(v) < 100:
            continue
        if "." not in tok and 1900 <= v <= 2100:
            continue
        if not _supported(v, pool):
            bad.append(v)
    return bad


def judge_one(rec: dict, chat) -> dict:
    kn = rec.get("key_numbers", [])
    kn_txt = "\n".join(f"- {k['label']} = {k['value']} {k['unit']} ({k['as_of']})" for k in kn)
    user = (f"QUESTION: {rec['question']}\n\nANSWER:\n{rec.get('answer_md','')}\n\n"
            f"KEY_NUMBERS:\n{kn_txt}\n\nScore now.")
    obj = {}
    for _ in range(2):
        try:
            body = chat(JUDGE_MODEL, [{"role": "system", "content": SYSTEM},
                                       {"role": "user", "content": user}], 1200)
            obj = LR.parse_json_object(body["choices"][0]["message"]["content"])
        except Exception as exc:  # noqa: BLE001
            obj = {"error": f"{type(exc).__name__}: {exc}"}
        if any(obj.get(d) is not None for d in ("grounded", "specific", "nohall")):
            break
    dims = {d: obj.get(d) for d in ("grounded", "specific", "dated", "answers", "nohall")}
    score = sum(v for v in dims.values() if isinstance(v, (int, float)))
    det_bad = deterministic_halluc(rec.get("answer_md", ""), kn)
    return {"id": rec["id"], "score": score, "dims": dims,
            "comment": obj.get("comment", ""), "judge_halluc": obj.get("hallucinated", []),
            "deterministic_halluc": det_bad, "error": obj.get("error")}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--only", default="")
    args = ap.parse_args(argv)

    doc = json.loads(DESK.read_text(encoding="utf-8"))
    recs = doc["questions"]
    only = set(x.strip() for x in args.only.split(",") if x.strip())
    if only:
        recs = [r for r in recs if r["id"] in only]
    if args.sample:
        recs = recs[:args.sample]

    def _chat(model, messages, max_tokens):
        for attempt in range(3):
            try:
                return LR.chat(model, messages, max_tokens=max_tokens)
            except Exception:  # noqa: BLE001
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))

    results = []
    t0 = time.time()
    for i, r in enumerate(recs, 1):
        j = judge_one(r, _chat)
        results.append(j)
        print(f"[{i}/{len(recs)}] {j['id']}: score={j['score']}/10 "
              f"dims={j['dims']} det_halluc={j['deterministic_halluc']}")
    results.sort(key=lambda x: x["score"])
    out = {"judge_model": JUDGE_MODEL, "n": len(results),
           "mean_score": round(sum(x["score"] for x in results) / max(1, len(results)), 2),
           "weakest5": [x["id"] for x in results[:5]],
           "results": results}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"mean {out['mean_score']}/10  weakest5={out['weakest5']}  {time.time()-t0:.1f}s -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
