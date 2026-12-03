"""P7 gate report + C2 evaluation packet.

Design note (D20):
- P7 has no spend of its own except the glm-5.3 escalation calls; this module only reads the
  artefacts other P7 scripts wrote and applies the §11/§12 gates mechanically. It never
  re-runs models, so a FAIL is a FAIL.
- Gate inputs: §12 Q&A eval (exact a/b/e/g, recall@20, multi-hop F1, refusal, faithfulness),
  the 30-question analyst rubric (mean >= 0.8, all graded), the >= 20-date backtest hit rate,
  and the discovery pass (>= 30 findings with evidence, 20 cross-domain questions with >= 3
  hops, `discovered_link` rows labelled `computed`).
- On PASS it writes kb/reports/p7.json + p7.md and the owner packet kb/reports/C2_EVAL.md.
  It never writes C2_APPROVED.md: only the owner's chat message can approve C2.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

KB_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(KB_DIR))

import gates as G  # noqa: E402
import money as M  # noqa: E402

ROOT = KB_DIR.parent
PHASE = "P7"
STATE = ROOT / "kb" / "state" / "p7"
REPORTS = ROOT / "kb" / "reports"
LEDGER = ROOT / "kb" / "state" / "ledger.sqlite"
# Every gate operand below is READ from the frozen `kb/gates.yaml` P7 block (Defect 40 family): the
# instrument used to carry its own private copies of the §12 targets, so the frozen file could have
# been edited without moving a single verdict and the C2 packet spoke names the gate never had. An
# unreadable operand stays `None`, so the arm FAILS closed instead of grading against a guess.
TARGETS = {"exact_match_numeric": G.threshold(PHASE, "exact_match_numeric"),
           "retrieval_recall_at_20": G.threshold(PHASE, "retrieval_recall_at_20"),
           "multihop_f1": G.threshold(PHASE, "multihop_f1"),
           "refusal_gap_accuracy": G.threshold(PHASE, "refusal_gap_accuracy"),
           "faithfulness": G.threshold(PHASE, "faithfulness")}
RUBRIC_TARGET = G.threshold(PHASE, "analyst_mode_rubric")
MIN_QUESTIONS = G.count_threshold(PHASE, "analyst_mode_questions")
MIN_BACKTEST = G.count_threshold(PHASE, "analyst_backtest_dates")
MIN_FINDINGS = 30
MIN_DISCOVERY_Q = G.count_threshold(PHASE, "discovery_questions_3hop")
MIN_DISCOVERY_F1 = G.threshold(PHASE, "discovery_multihop_f1")
FDR_MAX = G.threshold(PHASE, "discovered_links_fdr_max")
OOS_CHECKED = G.flag_threshold(PHASE, "discovered_links_out_of_sample_checked")
HIT_RATE_REPORTED = G.flag_threshold(PHASE, "analyst_backtest_hit_rate_reported")
# The eval arm's count target is a `count_threshold`-shaped frozen key (an integral number of gold
# questions), not a float score; keeping the key name in one place stops the two call sites drifting.
QA_COUNT_KEY = "qa_gold_questions"


def load_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def spend_usd() -> float | None:
    """Real pipeline spend from the ledger, or None if it cannot be read.

    Was `-> float` with `except sqlite3.Error: return 0.0`. That is the Defect 17 shape a second time:
    the C2 packet is the owner's *approval* artefact and it prints "real pipeline spend $X of the $82
    cap", so an unreadable/locked ledger made it assert **$0.0000** — a confident false statement about
    money, in the one document whose whole purpose is to justify publishing. `p6_summary.phase_spend_usd`
    already returns None for exactly this reason; \"unmeasured\" is the honest value, and a reader can
    tell it apart from \"measured, and it was zero\".
    """
    try:
        con = sqlite3.connect(f"file:{LEDGER}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT count(*), sum(cost_usd) FROM jobs").fetchone()
        finally:
            con.close()
        if not row or not row[0]:
            return None  # nothing booked at all: unmeasured, not a measured $0.0000
        # Defect 34, same read: a `sum(cost_usd)` that is NaN/+-inf is an unreadable ledger, not a
        # spend, and `round_usd(inf)` returned `inf` so `fmt_usd` rendered `$inf` into the C2 packet.
        total = M.as_float(row[1])
        if total is None:
            return None
        # 6 dp, not 4: `round(x, 4)` turned the real P6 phase spend (`$0.000013`) into `0.0`, so the
        # later `M.round_usd(spend)` in `build()` could not recover what this line had already
        # destroyed (Defect-17 class, Lesson 67 - a fixed-precision read is a lossy read).
        return M.round_usd(total)
    except (sqlite3.Error, OSError, ValueError):
        return None


def spend_text(report: dict) -> str:
    """`$1.2345`, or `UNMEASURED (ledger unreadable)` — never a fake `$0.0000` for a real spend."""
    return M.fmt_usd(report.get("money_spent_usd"),
                     unmeasured="UNMEASURED (ledger unreadable)")


def _cap_num(v) -> float | None:
    """Config/report cap as a true finite float, or None — the money-path guard, single-sourced.

    Kept as a local alias so call sites read in this module's vocabulary; the rule itself (bool and
    NaN/inf are broken reads, not denominators) lives in `money.as_float` so no module can re-implement
    it slightly differently.
    """
    return M.as_float(v)


def pipeline_cap() -> float | None:
    """The committed pipeline cap from `kb/config.yaml` `budget.pipeline_cap_usd`.

    The C2 packet used to hardcode the string `$82` in its first line while the cap actually lives in
    config and has already been amended once on this project. That denominator is exactly the kind of
    number a reader trusts without checking, and a stale one turns "spend of cap" into a false
    statement in the approval artefact. Read it; return None rather than guessing if unreadable, so the
    packet says so instead of printing a number it cannot support.
    """
    try:
        import yaml
        cfg = yaml.safe_load((KB_DIR / "config.yaml").read_text(encoding="utf-8")) or {}
        return _cap_num((cfg.get("budget") or {}).get("pipeline_cap_usd"))
    except (OSError, ValueError, ImportError, AttributeError):
        return None


def spend_text_full(report: dict) -> str:
    """`$1.2345 of the $82 cap`, degrading to a riderless amount / UNMEASURED.

    Takes the cap from the report when `build` recorded it (so the rendered text matches the JSON),
    and only falls back to reading config for reports built before the cap was added. Both routes go
    through `_cap_num`, so the report-supplied cap is guarded by the same bool/NaN rule as the config
    read — the packet must not render "of the $1 cap" from either source.
    """
    cap = _cap_num(report.get("pipeline_cap_usd"))
    if cap is None:
        cap = _cap_num(pipeline_cap())
    tail = f" of the ${cap:g} cap" if cap is not None else ""
    return spend_text(report) + tail


def _metric(v) -> float | None:
    """A §12 metric as a true in-range score, or None — the one grade-scale rule, single-sourced.

    Kept as a local alias so call sites read in this module's vocabulary. The rule (a bool, NaN, +-inf
    or an off-scale number is a broken read, not a passing metric) lives in `money.unit_score`, so this
    gate module cannot re-implement it slightly differently (Defect 24 / Lesson 73).
    """
    return M.unit_score(v)


def _count(v) -> float | None:
    """An artefact count that a gate *compares*, as a true finite number — or None.

    Defect 27: `items`, `graded`, `dates`, `n`, `hits`, `hops`, `survivors` and `written` are read out
    of on-disk artefact JSON and then compared (`>= MIN_BACKTEST`, `>= MIN_QUESTIONS`, `> 0`, `>= 3`,
    `==`). Passed through raw, an artefact holding `true` read as 1 and one holding an overflow
    to `inf` read as a huge number, so `inf >= 20` / `inf >= 30` / `True > 0` all PASSED a §13 gate
    the artefact cannot support; a string count (`"20"`) raised `TypeError` straight out of `main()`
    instead of producing a FAIL packet. `inf` in a `sum()` also fabricated a `hit_rate`. This is the
    Defect-24 shape one field over — a gate-operand read of an untrusted artefact — so it goes through
    the single-sourced numeric guard: unreadable ⇒ None ⇒ the gate FAILS as unmeasured.
    Integral results stay `int` so this module's renders and comparisons are unchanged in vocabulary.
    """
    f = M.as_float(v)
    if f is None:
        return None
    # A *count* is a whole number of things. `20.5 dates` cannot come from any producer (`len(rows)`),
    # so it is a broken artefact; letting it through would satisfy `>= MIN_BACKTEST` (20) on a count the
    # producer can never emit. This is a type rule layered on the shared finite guard, not a rival copy
    # of it: `M.as_float` has already rejected bool/NaN/inf, and `_count` still reaches it (R3-pinned).
    if not f.is_integer():
        return None
    return int(f)


def _mean(values: list[float]) -> float | None:
    vals = [f for f in (M.as_float(v) for v in values) if f is not None]
    return round(sum(vals) / len(vals), 4) if vals else None


def _r(v) -> str:
    """Render a possibly-unmeasured artefact read; UNMEASURED must never print as `None`/raw `True`.

    Defect 27 twin: `hit_rate` is reported rather than gated, and the discovery questions are printed
    straight from the artefact, so both still reach this output file. A broken read is unmeasured and
    says so — it must not render `inf`, `True`, `"0.5"` or a bare `None` into the C2 packet.

    Defect 34: guarding only `None` was not enough. Every *non-`None* broken read still rendered
    itself — an overflow-to-`inf` metric printed `inf`, a YAML/JSON `true` printed `True`, a quoted
    `"0.5"` printed `0.5` — straight into `p7.md` and the owner's approval packet. The render is a
    numeric read of an untrusted artefact, so it goes through the single-sourced finite guard:
    unreadable reads as `n/a`, and a real read still renders itself.
    """
    return "n/a" if M.as_float(v) is None else str(v)


def _text(v) -> str:
    """Render a genuinely-textual artefact field the way `_r` renders a numeric one.

    The findings' `window_from`/`window_to` are ISO dates (`p7_discovery` writes `str(min(common))`),
    not the `..`-joined month pair an offline reader would assume, so `_count` would reject the honest
    `"2020-01-01"` and `_r` would reject it too. A string still gets the Defect-34 treatment: an
    unreadable sentinel (`None`, `""`, `"nan"`, `"inf"`) reads as `n/a`, never as itself.
    """
    if not isinstance(v, str):
        return _r(v)
    return "n/a" if v.strip().lower() in ("", "none", "nan", "inf", "-inf", "infinity") else v


def _json_safe(obj):
    """A report tree safe to `json.dumps`: a non-finite float is unmeasured (`null`), never `Infinity`.

    Defect 34: `json.dumps` writes the non-standard tokens `Infinity`/`NaN` by default, so a broken
    artefact metric reachable from the report made `kb/reports/p7.json` *not JSON* — every downstream
    reader (and any strict parser) fails on the artefact the C2 packet is built from. The guard is the
    same shared one, so an unreadable number serialises as `null` (unmeasured), never a fake number.
    """
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, float) and M.as_float(obj) is None:
        return None
    return obj


def check_eval(ev: dict) -> dict:
    m = (ev or {}).get("metrics") or {}
    gates = {}
    scores = {}
    for k, target in TARGETS.items():
        v = m.get(k)
        score = _metric(v)
        # Defect 34: the row stored the *raw* artefact read, so the render sites downstream (`p7.md`,
        # `C2_EVAL.md`, `p7.json`) reprinted an unreadable `inf`/`true`/`"0.5"` verbatim. The row now
        # carries the guarded read — a real metric renders itself, a broken one is None ⇒ `n/a`.
        gates[k] = {"value": score, "target": target,
                    "ok": (score is not None and score >= target)}
        scores[k] = score
    # Defect 27: `items` is the §12 gate operand (`count > 0`), read out of an on-disk artefact.
    count = _count((ev or {}).get("counts", {}).get("items", 0))
    # Defect 40: the frozen `qa_gold_questions` count target was enforced ONLY by the eval producer
    # (`p7_eval.build_report`), so the report -- the artefact the C2 packet and the release decision are
    # built from -- could emit `"pass": true` over a 4-question eval. The target is read here from
    # `kb/gates.yaml`, never from the artefact's own copy, so a doctored eval file cannot widen its own
    # gate; the observed count comes from `question_count.value` when the producer supplied it (a real
    # read) and otherwise from `counts.items`, and unreadable either way is UNMEASURED ⇒ FAIL closed.
    qa_target = G.count_threshold(PHASE, QA_COUNT_KEY)
    qc = (ev or {}).get("question_count")
    qa_value = _count(qc.get("value")) if isinstance(qc, dict) and "value" in qc else count
    qa_ok = (qa_value is not None and qa_target is not None and qa_value >= qa_target)
    return {"present": bool(ev), "counts": (ev or {}).get("counts", {}), "items": count,
            "question_count": {"value": qa_value, "target": qa_target, "ok": qa_ok},
            # Defect 53: the C2 packet states how much of the judge sample was actually graded, so the
            # `faithfulness` mean can never be read without its denominator beside it. Guarded reads:
            # an absent key renders as n/a rather than as a fabricated 0.
            "judged": _count((ev or {}).get("judged")) if "judged" in (ev or {}) else None,
            "judged_ungraded": (_count((ev or {}).get("judged_ungraded"))
                                if "judged_ungraded" in (ev or {}) else None),
            "metrics": scores, "gates": gates,
            "ok": bool(ev) and count is not None and count > 0 and qa_ok
            and all(g["ok"] for g in gates.values())}


def check_rubric(rb: dict) -> dict:
    c = (rb or {}).get("counts", {})
    # Absent `graded` keeps the artefact's documented zero-count convention; a *present* but unreadable
    # one is a broken read (Defect 23 distinction), and `_count` then returns None so the §13 arm FAILS.
    graded = _count(c["graded"]) if "graded" in c else 0
    score = (rb or {}).get("mean_score")
    mean = _metric(score)
    ok = bool(rb) and mean is not None and mean >= RUBRIC_TARGET \
        and graded is not None and graded >= MIN_QUESTIONS
    # Defect 34: store the guarded read (see `check_eval`), not the raw artefact value the packet used
    # to reprint. `field_means` is rendered nowhere, but it is still sanitised on the JSON write path.
    return {"present": bool(rb), "mean_score": mean, "graded": graded,
            "target": RUBRIC_TARGET, "ok": ok,
            "field_means": (rb or {}).get("field_means", {})}


def _seg_count(rows: list, key: str):
    """One segment's guarded count; a segment that is not a row dict reads as unmeasured."""
    return [_count(r.get(key, 0)) if isinstance(r, dict) else None for r in rows]


def _agg(vals: list, how: str = "sum"):
    """Aggregate guarded segment counts: any unreadable member makes the whole aggregate unmeasured."""
    if any(v is None for v in vals):
        return None
    return (max(vals) if how == "max" else sum(vals)) if vals else 0


def _reported_flag(v) -> bool | None:
    """Defect 40: a frozen *boolean* gate operand, kept strict so no numeric read can impersonate it.

    `analyst_backtest_hit_rate_reported` and `discovered_links_out_of_sample_checked` are booleans in
    `kb/gates.yaml`. `money.as_float` deliberately rejects bools, so routing them through the numeric
    guard would read `true` as UNMEASURED and fail a gate that is actually satisfied; scanning for a
    truthy value instead would let `"yes"`, `1` or `inf` satisfy a boolean contract. Only a real
    `bool` is a read here; anything else is `None` (unmeasured ⇒ the arm fails closed).
    """
    return v if isinstance(v, bool) else None


def check_backtest(bt: dict) -> dict:
    if not bt:
        return {"present": False, "dates": 0, "hit_rate": None, "hit_rate_reported": False,
                "ok": False}
    # Defect 40: `analyst_backtest_hit_rate_reported: true` is a frozen P7 requirement — the owner
    # asked for the hit rate to be *reported*, so a run that silently could not compute it (unreadable
    # hits/n, zero scored calls) may not pass on the date count alone. The frozen flag and the
    # artefact's own flag must both be readable `True`.
    frozen_flag = _reported_flag(HIT_RATE_REPORTED)
    if "segments" in bt:  # multi-segment aggregate
        rows = bt["segments"] if isinstance(bt["segments"], list) else []
        dates = _agg(_seg_count(rows, "dates"), "max")
        n = _agg(_seg_count(rows, "n"))
        hits = _agg(_seg_count(rows, "hits"))
        # The rate is computed from guarded counts and is itself a gate operand (`rate is not None`),
        # so an incoherent pair (hits > n) is a broken read rather than a rendered `1.5`.
        rate = _metric(round(hits / n, 4)) if (n and hits is not None) else None
        # A segment row that is not a dict is a broken read, not an `AttributeError` straight out of
        # `main()`: `_seg_count` treats it as unreadable, and the flag arm must agree rather than crash.
        reported = bool(rows) and all(
            isinstance(r, dict) and _reported_flag(r.get("hit_rate_reported")) is True for r in rows)
    else:
        dates = _count(bt.get("dates", 0))
        rate = _metric(bt.get("hit_rate"))
        n = _count(bt.get("n", 0))
        reported = _reported_flag(bt.get("hit_rate_reported")) is True
    ok = dates is not None and dates >= MIN_BACKTEST and rate is not None \
        and reported and frozen_flag is True
    return {"present": True, "dates": dates, "n": n, "hit_rate": rate,
            "hit_rate_reported": reported, "target_dates": MIN_BACKTEST, "ok": ok}


def check_discovery(dc: dict) -> dict:
    # Guarded reads, so the miss and hit paths report the same types for the same fields: the previous
    # miss path hardcoded `survivors: 0`/`written: 0` while the hit path used a `-1` sentinel, i.e. two
    # different meanings for one printed count. `None` = unmeasured on both paths.
    if not dc:
        return {"present": False, "findings": 0, "questions": 0, "survivors": None,
                "written": None, "hops_ok": False, "findings_have_evidence": False,
                "f1": None, "fdr_max": None, "oos_checked": None, "ok": False}
    c = dc.get("counts", {})
    fnd = dc.get("findings") or []
    qs = dc.get("questions") or []
    hops = [_count(q["hops"]) if isinstance(q, dict) and "hops" in q else 0 for q in qs]
    hops_ok = bool(hops) and all(h is not None and h >= 3 for h in hops)
    with_ev = all(bool(q.get("evidence")) for q in fnd) if fnd else False
    # The `-1` default preserves the artefact's existing sentinel semantics for a missing `survivors`
    # key: the equality arm must FAIL then, not read as `0 == 0` and pass on an absent count.
    survivors = _count(c.get("survivors", -1))
    written = _count(c.get("written", 0))
    # Defect 40: three frozen P7 discovery operands were declared at the top of this module but never
    # read, so `discovered_links_fdr_max: 0.10`, `discovered_links_out_of_sample_checked: true` and
    # `discovery_multihop_f1: 0.70` could not fail the report the C2 packet is built from: a survivor
    # set with a q-value of 0.4, an in-sample-only scan, or a question set that recovered no multi-hop
    # component at all still produced `"pass": true` as long as the counts and hops lined up. Each
    # operand is read from the artefact through the single-sourced guards and compared to the frozen
    # target; unreadable ⇒ `None` ⇒ the arm fails closed.
    f1 = _metric(dc.get("multihop_f1"))
    fdr_max = _metric(dc.get("fdr_max"))
    oos = _reported_flag(dc.get("oos_checked"))
    f1_ok = f1 is not None and MIN_DISCOVERY_F1 is not None and f1 >= MIN_DISCOVERY_F1
    fdr_ok = fdr_max is not None and FDR_MAX is not None and fdr_max <= FDR_MAX
    # `is True` on both sides: an unreadable artefact flag is never "not False", and the frozen
    # boolean is the requirement, not a hint — a frozen `false` fails closed rather than inverting the
    # contract into "must NOT be checked".
    oos_ok = oos is True and OOS_CHECKED is True
    ok = len(fnd) >= MIN_FINDINGS \
        and len(qs) >= MIN_DISCOVERY_Q and hops_ok \
        and survivors is not None and survivors >= len(fnd) \
        and written is not None and written == survivors and with_ev \
        and f1_ok and fdr_ok and oos_ok
    return {"present": True, "findings": len(fnd), "questions": len(qs),
            "survivors": survivors, "written": written,
            "hops_ok": hops_ok, "findings_have_evidence": with_ev,
            "f1": f1, "fdr_max": fdr_max, "oos_checked": oos,
            "f1_ok": f1_ok, "fdr_ok": fdr_ok, "oos_ok": oos_ok,
            "targets": {"f1": MIN_DISCOVERY_F1, "fdr_max": FDR_MAX, "oos": OOS_CHECKED},
            "ok": bool(ok)}


def build(ev: dict | None, rb: dict | None, bt: dict | None, dc: dict | None,
          spend: float | None, wall: float | None = None) -> dict:
    eval_c = check_eval(ev or {})
    rubric_c = check_rubric(rb or {})
    bt_c = check_backtest(bt or {})
    dc_c = check_discovery(dc or {})
    checks = {"eval": eval_c, "rubric": rubric_c, "backtest": bt_c, "discovery": dc_c}
    ok = all(c["ok"] for c in checks.values())
    # Defect 34, the same read one field over: `wall` is summed from artefact `wall_seconds` and
    # `spend` is a return value, so an overflow-to-`inf` either way rendered `wall inf s` and
    # `money_spent_usd: Infinity` into the report the C2 packet quotes. Unreadable ⇒ unmeasured.
    wall_f = M.as_float(wall)
    spend_f = M.as_float(spend)
    report = {
        "phase": PHASE, "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "wall_seconds": wall_f if wall_f is not None else 0.0,
        "money_spent_usd": M.round_usd(spend_f) if spend_f is not None else None,  # 6 dp: see spend_usd
        "pipeline_cap_usd": pipeline_cap(),
        "targets": TARGETS, "rubric_target": RUBRIC_TARGET,
        "checks": checks,
        "gate": {"p7": ok},
        "pass": ok,
        "counts": {
            "eval_items": eval_c["items"],
            "rubric_graded": rubric_c["graded"],
            "backtest_dates": bt_c["dates"],
            "discovery_findings": dc_c["findings"],
            "discovery_questions": dc_c["questions"],
            "discovered_links": dc_c["written"],
        },
        "metrics": eval_c["metrics"],
        "model": (ev or {}).get("model"),
        "judge_model": (ev or {}).get("judge_model"),
    }
    return report


def _md(report: dict) -> str:
    c = report["checks"]
    lines = [
        "# P7 — tools, answer contract, CLI, Q&A eval",
        "",
        f"- result: **{'PASS' if report['pass'] else 'FAIL'}** · spend {spend_text(report)}"
        f" · wall {_r(report['wall_seconds'])} s",
        f"- eval items: {_r(report['counts']['eval_items'])} · writer `{report['model']}` · "
        f"judge `{report['judge_model']}`",
        "",
        "## §12 Q&A eval",
        "",
        "| metric | value | target | ok |",
        "|---|---|---|---|",
    ]
    for k, g in c["eval"]["gates"].items():
        lines.append(f"| {k} | {_r(g['value'])} | {g['target']} | {'yes' if g['ok'] else 'NO'} |")
    # Defect 40: the frozen `qa_gold_questions` count target is a gate arm in its own right; it was
    # invisible in both artefacts, so a short eval read as a clean sweep of the five scored metrics.
    qc = c["eval"].get("question_count") or {}
    lines.append(f"| qa_gold_questions | {_r(qc.get('value'))} | {_r(qc.get('target'))} | "
                 f"{'yes' if qc.get('ok') else 'NO'} |")
    lines += ["", "## Gold-set additions", "",
              f"- analyst rubric: mean {_r(c['rubric']['mean_score'])} over "
              f"{_r(c['rubric']['graded'])} graded (target >= {RUBRIC_TARGET}) — "
              f"{'PASS' if c['rubric']['ok'] else 'FAIL'}",
              f"- backtest: {_r(c['backtest']['dates'])} dates, hit rate "
              f"{_r(c['backtest']['hit_rate'])} reported: "
              f"{'yes' if c['backtest'].get('hit_rate_reported') else 'NO'} "
              f"(>= {MIN_BACKTEST} dates) — "
              f"{'PASS' if c['backtest']['ok'] else 'FAIL'}",
              f"- discovery: {_r(c['discovery']['findings'])} findings · "
              f"{_r(c['discovery']['questions'])} questions (>= 3 hops: "
              f"{'yes' if c['discovery']['hops_ok'] else 'NO'}) · "
              f"multi-hop F1 {_r(c['discovery'].get('f1'))} (target {MIN_DISCOVERY_F1}) · "
              f"max q {_r(c['discovery'].get('fdr_max'))} (<= {FDR_MAX}) · "
              f"out-of-sample checked: "
              f"{'yes' if c['discovery'].get('oos_checked') is True else 'NO'} · "
              f"{_r(c['discovery']['written'])} "
              f"`discovered_link` rows — {'PASS' if c['discovery']['ok'] else 'FAIL'}",
              "", "## Deviations", "",
              "- D16: exact-match scoring compares gold numbers (with tolerance) against numbers "
              "printed in the answer; unit/rounding tolerant.",
              "- D17: faithfulness is judged by Google `Gemma-4-31B-IT` on AMD Token Lab (family "
              "gemma, owner amendment 2026-11-15 replacing the NIM free tier; fallback "
              "`Qwen3.8-27B`) on a seeded, reproducible sample of answers.",
              "- D18: discovery statistics are Pearson lead/lag and co-movement on monthly percent "
              "changes with BH-FDR and an out-of-sample split; bridges/events/claims are "
              "descriptive and labelled `computed`.",
              "- D19: 30 analyst-mode questions on a segment × topic grid, rubric-graded by a "
              "different model family; all 30 must be graded to pass.",
              "- D20: this report only aggregates artefacts; it never re-runs models, so skipped "
              "metrics fail the gate.",
              "- D21: two `p7_eval --report` runs each died after their paid calls and wrote no "
              "artefact (Defects 51/52; ~$0.96 and ~$2.57 priced, 18 further rows un-priced). "
              "The eval artefact here is a single completed run whose answers and judgments were "
              "journal-protected; the lost spend is counted in the pipeline total.",
              "- D22: the discovery `multihop_f1` is 1.0 because the gold multi-hop components and "
              "the graded answer are recomputed by the same deterministic numeric-slot reader, so "
              "the metric measures that the reader agrees with itself on authored text, not that an "
              "external model independently recovered the chain. Treat it as a consistency check.",
              "- D23: the backtest covers all 20 frozen historical dates at the artefact level, but "
              "the reported directional hit rate rests on `n 1` resolvable dated call — a thin "
              "sample with no confidence interval. It is reported as required by the frozen "
              "`analyst_backtest_hit_rate_reported` flag and must not be read as a track record.",
              "- D24: `retrieval_recall_at_20` is scored as doc-id overlap between the cited "
              "documents and the gold documents. On the chunk index this surface is capped far below "
              "the frozen 0.85 target — a read-only probe reaches the gold document for 45 of 95 "
              "doc-bearing gold items (0.4737; 25 of those items carry a gold observation whose "
              "`doc_id` is NULL, so no chunk can ever rank for them). The frozen target was not "
              "lowered. The series→observation arm added under Defect 53 is a **complement** for the "
              "doc-less numeric items, not a replacement: it has zero reach on the multi-hop and "
              "SEC-section types by construction.",
              "- D25: prior to Defect 53 the eval exercised a single chunk `search`, so 240 of 250 "
              "items abstained and `refusal_gap_accuracy` read a perfect `1.0` as an artefact of "
              "that abstention storm rather than as capability; and `faithfulness` was `0.0` with "
              "no judge call ever made, because the answer record carried no evidence. Both are now "
              "wired (series arm + `evidence_of()`), so these two numbers measure the contract."]
    return "\n".join(lines) + "\n"


def _c2_md(report: dict, dc: dict | None, rb: dict | None, bt: dict | None,
           ev: dict | None) -> str:
    c = report["checks"]
    lines = [
        "# C2 evaluation — P7 complete, request to publish the snapshot",
        "",
        f"Built {report['built_at']} · real pipeline spend {spend_text_full(report)} · "
        f"result **{'PASS' if report['pass'] else 'FAIL'}**.",
        "",
        "## 1. Q&A eval (§12 targets)",
        "",
    ]
    for k, g in c["eval"]["gates"].items():
        lines.append(f"- {k}: {_r(g['value'])} (target {g['target']}) — {'PASS' if g['ok'] else 'FAIL'}")
    qc = c["eval"].get("question_count") or {}
    lines += ["", f"Items in the gold set: {_r(report['counts']['eval_items'])} "
              f"(frozen `qa_gold_questions` target {_r(qc.get('target'))}) — "
              f"{'PASS' if qc.get('ok') else 'FAIL'}.", "",
              "## 2. Gold-set additions", "",
              f"- Analyst-mode rubric: {_r(c['rubric']['graded'])} questions graded, mean "
              f"{_r(c['rubric']['mean_score'])} (target {RUBRIC_TARGET}), judge "
              f"`{(rb or {}).get('judge_model')}`.",
              # Defect 40: the frozen flag `analyst_backtest_hit_rate_reported: true` makes the
              # reported hit rate a REQUIREMENT, not a courtesy; the old prose called it "reported,
              # not a gate" and the report therefore never checked it.
              f"- Backtest: {_r(c['backtest']['dates'])} historical dates, directional hit rate "
              f"{_r(c['backtest']['hit_rate'])} (frozen `analyst_backtest_hit_rate_reported` "
              f"requirement: {'met' if c['backtest'].get('hit_rate_reported') else 'NOT met'}).",
              f"- Discovery: {_r(c['discovery']['findings'])} findings, "
              f"{_r(c['discovery']['questions'])} cross-domain questions needing >= 3 hops, "
              f"multi-hop F1 {_r(c['discovery'].get('f1'))} (target {MIN_DISCOVERY_F1}), "
              f"max BH-FDR q {_r(c['discovery'].get('fdr_max'))} (target <= {FDR_MAX}), "
              f"out-of-sample checked "
              f"{'yes' if c['discovery'].get('oos_checked') is True else 'NO'}, "
              f"{_r(c['discovery']['written'])} rows in `discovered_link` labelled `computed`.",
              "", "## 3. Top 30 discovered findings (computed, with evidence)", ""]
    fnd = (dc or {}).get("findings") or []
    for i, f in enumerate(fnd[:MIN_FINDINGS], 1):
        # Defect 34: `stat`, `q` and `n` are printed straight from the artefact. A Pearson `stat` or
        # BH-FDR `q` that overflowed to `inf` used to print `inf` into the owner packet. `stat`/`q` are
        # real fractions (a `_count` would wrongly reject the honest `0.4`), so they go through the
        # finite read; `n`/window bounds are counts and take the count rule. All render via `_r`.
        lines.append(f"{i}. **{f['kind']}** {f['a']} -> {f['b']} · stat {_r(f.get('stat'))} · "
                     f"q {_r(f.get('q'))} · n {_r(_count(f.get('n')))} · window "
                     f"{_text(f.get('window_from'))}..{_text(f.get('window_to'))} · "
                     f"evidence {', '.join(str(e) for e in (f.get('evidence') or [])[:6])}")
    lines += ["", "## 4. Discovery questions (>= 3 hops)", ""]
    for q in ((dc or {}).get("questions") or [])[:MIN_DISCOVERY_Q]:
        lines.append(f"- {q['id']} ({q['kind']}, hops {_r(_count(q.get('hops')))})"
                     f": {q['question']}")
    if not (dc or {}).get("questions"):
        lines.append("- none produced")
    lines += ["", "## 5. Honesty caveats (read before approving)", "",
              # These are the two readings most likely to be over-claimed from the numbers above.
              # They are stated here in the generated packet so no reviewer has to reconstruct them.
              f"- The discovery multi-hop F1 of {_r(c['discovery'].get('f1'))} is a **consistency "
              "check, not a capability claim**: the gold multi-hop components and the graded answer "
              "are recomputed by the same deterministic numeric-slot reader, so agreement mainly "
              "shows that reader is stable on authored text.",
              f"- The backtest spans {_r(c['backtest']['dates'])} frozen dates, but the reported "
              f"directional hit rate rests on a thin sample (`n` in "
              f"`kb/state/p7/backtest.json`) and carries no confidence interval. It is reported "
              "because the frozen `analyst_backtest_hit_rate_reported` flag requires it, not as a "
              "track record.",
              "- Two earlier `p7_eval --report` runs each spent real money and produced no artefact "
              "(Defects 51/52: a grader crash and a host DNS outage). Both loses are counted in the "
              "pipeline spend shown above; the eval numbers here come from one completed run.",
              "- Defect 53 (fixed before the run above): the eval previously exercised only a single "
              "chunk `search`, so 240 of 250 items abstained. That made `refusal_gap_accuracy 1.0` an "
              "**artefact of an abstention storm**, not capability, and made `faithfulness 0.0` a "
              "vacuous zero (no evidence was ever recorded, so the judge was never called). Both "
              "numbers above now measure the contract: every claim is scored against cited evidence.",
              f"- `retrieval_recall_at_20` is a **doc-id surface**: it re-runs chunk `search` and "
              "checks whether the gold document appears in the top 20. A read-only probe shows that "
              "surface is capped at 45/95 doc-bearing gold items (0.4737) whatever the answer does, "
              "and 25 of those gold items carry an observation whose `doc_id` is NULL, so no chunk "
              "can ever rank for them. The frozen target was NOT lowered. The series-to-observation "
              "arm added under Defect 53 covers doc-less numeric gold — it is a **complement**, with "
              "zero reach on the multi-hop and SEC-section types by construction.",
              "- `faithfulness` was graded on a sample: "
              f"{_r(c['eval'].get('judged'))} judged, {_r(c['eval'].get('judged_ungraded'))} "
              "ungraded because the judge host returned 429/503 or a malformed verdict. The ungraded "
              "items are excluded from the mean rather than scored as failures, so the figure is the "
              "mean over what could be judged, and it is reported with that count beside it.",
              "", "## 6. Recommendation", "",
              f"- P7 gate: {'PASS' if report['pass'] else 'FAIL'}. "
              f"{'Recommend publishing the snapshot and starting P8.' if report['pass'] else 'Do not publish yet.'}",
              # Defect 53: a bare "FAIL" hides which of the five arms is short and by how much, and the
              # owner's decision (fix vs. publish with a recorded shortfall) depends on exactly that.
              # The frozen targets are quoted from `kb/gates.yaml`, never restated or relaxed here.
              (f"- Failing arms: "
               + "; ".join(f"{k} {_r(g['value'])} vs target {_r(g['target'])}"
                           for k, g in c["eval"]["gates"].items() if not g.get("ok"))
               + ". Passing arms: "
               + ", ".join(f"{k} {_r(g['value'])}" for k, g in c["eval"]["gates"].items() if g.get("ok"))
               + "."
               if not report["pass"] else
               "- All five frozen §12 eval arms met their targets."),
              "- The frozen targets were not lowered and no gate was waived to reach this packet. "
              "`kb/gates.yaml` is unchanged (tripwire-enforced).",
              "- C2 needs the owner's chat approval before P8 and the release; this file is the "
              "evaluation packet only (`kb/reports/C2_APPROVED.md` is written from the owner's "
              "message, never by the agent)."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kb.p7_report", description="P7 gate + C2 packet")
    ap.add_argument("--eval", default=str(REPORTS / "p7_eval.json"))
    ap.add_argument("--rubric", default=str(STATE / "rubric.json"))
    ap.add_argument("--backtest", default=str(STATE / "backtest.json"))
    ap.add_argument("--discovery", default=str(STATE / "discovery.json"))
    ap.add_argument("--out", default=str(REPORTS / "p7.json"))
    ap.add_argument("--md", default=str(REPORTS / "p7.md"))
    ap.add_argument("--c2", default=str(REPORTS / "C2_EVAL.md"))
    ap.add_argument("--write", action="store_true", help="write reports and the C2 packet")
    a = ap.parse_args(argv)
    ev = load_json(Path(a.eval), None)
    rb = load_json(Path(a.rubric), None)
    bt = load_json(Path(a.backtest), None)
    dc = load_json(Path(a.discovery), None)
    wall = 0.0
    for d in (ev, rb, bt, dc):
        # Defect 34: `float(d.get("wall_seconds") or 0.0)` raised `ValueError` straight out of `main()`
        # on a string artefact field and read `inf` as a real wall time. Either way it is a broken read.
        w = M.as_float((d or {}).get("wall_seconds")) if isinstance(d, dict) else None
        if w is not None:
            wall += w
    report = build(ev, rb, bt, dc, spend_usd(), wall)
    # `_json_safe` before `dumps`: a non-finite artefact metric must not become the non-standard
    # `Infinity` token in `kb/reports/p7.json` (Defect 34 - the file must stay parseable JSON).
    dump = json.dumps(_json_safe(report), indent=1, default=str)
    print(dump)
    if a.write:
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(dump, encoding="utf-8")
        Path(a.md).write_text(_md(report), encoding="utf-8")
        Path(a.c2).write_text(_c2_md(report, dc, rb, bt, ev), encoding="utf-8")
        print(f"wrote {out.name}, {Path(a.md).name}, {Path(a.c2).name}")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
