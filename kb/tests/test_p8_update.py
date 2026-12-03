"""P8 incremental-update tests — PLAN §13.1 plan projection and the §12.2 regression leg.

The P8 gate is `weekly_dry_run_cost_usd_max`. These tests pin the properties that make the dry run
evidence rather than decoration:

  * Defect 58 — step 6 priced the frozen 250-question *gold* set (P7's artefact) at the paid ask
    rate. Plan §12.2 defines the CI regression subset as auto-generated *synthetic* questions, so
    step 6 must read `kb/state/gold/synthetic_regression.json` and must not silently fall back to
    the gold set. A 30-question synthetic set must price below a 250-question gold set.
  * Defect 60 — `plan_update` read `series.created_at`, a column that does not exist. The
    exception was swallowed and reported as `0`, i.e. "no new series this week" as a silent scope
    cut. Freshness must be read from `observation.ingested_at`, and an unreadable source must be
    reported as unknown, never as a confident zero.

No test here reads the live DB or spends money: `plan_update`/`dry_run` are exercised with
injected plans, monkeypatched rates and monkeypatched cap.
"""
from __future__ import annotations

import json

import pytest

from kb import update as U


def _rates(extract=0.001, resolve=0.01, regression=0.002):
    return {
        "extraction": {"per_call_usd": extract, "pass": "p4c_bulk", "spend_usd": 1.0,
                       "calls": 1000, "source": "test"},
        "resolver": {"per_call_usd": resolve, "pass": "p4b_ref_sup", "spend_usd": 1.0,
                     "calls": 100, "source": "test"},
        "regression": {"per_call_usd": regression, "pass": "p7_ask", "spend_usd": 1.0,
                       "calls": 100, "source": "test"},
    }


def _plan(**steps):
    base = {"1_mds_by_sha": 0, "2_series_to_observations": 0, "3_chunks_to_embed_then_extract": 0,
            "4_new_aliases_to_resolve": 0, "5_month_leaves_rebuilt_by_input_hash": 0,
            "6_regression_subset": 0}
    base.update(steps)
    return {"steps": base, "lookback_days": 14}


# ------------------------------------------------------------------ step 6: the synthetic set
def test_regression_size_reads_synthetic_set_not_gold(monkeypatch, tmp_path):
    """Defect 58: step 6 must read the §12.2 synthetic artefact, never `gold_set.json`."""
    syn = tmp_path / "synthetic_regression.json"
    syn.write_text(json.dumps({"size": 30, "items": [{}] * 30}), encoding="utf-8")
    monkeypatch.setattr(U, "SYN", syn)
    assert U._regression_size() == 30


def test_regression_size_ignores_a_gold_set_left_on_disk(monkeypatch, tmp_path):
    """A large gold set must not leak into the P8 projection: the gold path is not consulted."""
    syn = tmp_path / "synthetic_regression.json"
    syn.write_text(json.dumps({"size": 4, "items": [{}] * 4}), encoding="utf-8")
    gold = tmp_path / "gold_set.json"
    gold.write_text(json.dumps({"items": [{}] * 250}), encoding="utf-8")
    monkeypatch.setattr(U, "SYN", syn)
    assert U._regression_size() == 4


def test_regression_size_falls_back_to_generator_default_when_absent(monkeypatch, tmp_path):
    """A missing artefact prices the generator's CI default, not zero work."""
    import p8_regression as R

    monkeypatch.setattr(U, "SYN", tmp_path / "nope.json")
    assert U._regression_size() == R.DEFAULT_SIZE


def test_regression_size_uses_item_count_when_size_is_missing(monkeypatch, tmp_path):
    syn = tmp_path / "s.json"
    syn.write_text(json.dumps({"items": [{"id": 1}, {"id": 2}]}), encoding="utf-8")
    monkeypatch.setattr(U, "SYN", syn)
    assert U._regression_size() == 2


def test_broken_synthetic_artefact_is_not_silently_zero(monkeypatch, tmp_path):
    """Malformed JSON must not be read as 'no regression work'."""
    import p8_regression as R

    syn = tmp_path / "s.json"
    syn.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(U, "SYN", syn)
    assert U._regression_size() == R.DEFAULT_SIZE


# ------------------------------------------------------------------ dry run pricing
def test_dry_run_prices_each_step_at_its_own_pass(monkeypatch):
    monkeypatch.setattr(U, "_rates", lambda: _rates())
    monkeypatch.setattr(U.G, "threshold", lambda *a, **k: 1.0)
    monkeypatch.setattr(U, "_router_key_present", lambda: False)
    rep = U.dry_run(plan=_plan(**{"1_mds_by_sha": 100, "6_regression_subset": 30}))
    assert rep["cost_breakdown"]["extraction"]["calls"] == 100
    assert rep["cost_breakdown"]["extraction"]["per_call_usd"] == 0.001
    assert rep["cost_breakdown"]["regression"]["calls"] == 30
    assert rep["cost_breakdown"]["regression"]["per_call_usd"] == 0.002
    assert rep["projected_cost_usd"] == pytest.approx(100 * 0.001 + 30 * 0.002)


def test_regression_leg_excluded_when_disabled(monkeypatch):
    monkeypatch.setattr(U, "_rates", lambda: _rates())
    monkeypatch.setattr(U.G, "threshold", lambda *a, **k: 1.0)
    rep = U.dry_run(plan=_plan(**{"6_regression_subset": 30}), include_regression=False)
    assert rep["call_projection"]["regression_calls"] == 0
    assert rep["cost_breakdown"]["regression"]["cost_usd"] == 0.0


def test_alias_batching_ceil_divides(monkeypatch):
    monkeypatch.setattr(U, "_rates", lambda: _rates())
    monkeypatch.setattr(U.G, "threshold", lambda *a, **k: 1.0)
    # 101 aliases at 50 per call -> 3 calls, not 2.
    rep = U.dry_run(plan=_plan(**{"4_new_aliases_to_resolve": 101}))
    assert rep["call_projection"]["resolve_calls"] == 3


def test_projection_fails_closed_when_cap_unreadable(monkeypatch):
    monkeypatch.setattr(U, "_rates", lambda: _rates())
    monkeypatch.setattr(U.G, "threshold", lambda *a, **k: None)
    rep = U.dry_run(plan=_plan(**{"1_mds_by_sha": 1}))
    assert rep["pass"] is False
    assert any(r.startswith("cap_unreadable") for r in rep["reasons"])


def test_projection_fails_closed_when_a_working_family_has_no_measured_rate(monkeypatch):
    monkeypatch.setattr(U.G, "threshold", lambda *a, **k: 1.0)
    bad = _rates()
    bad["extraction"]["per_call_usd"] = None
    monkeypatch.setattr(U, "_rates", lambda: bad)
    rep = U.dry_run(plan=_plan(**{"1_mds_by_sha": 5}))
    assert rep["pass"] is False
    assert rep["projected_cost_usd"] is None
    assert any("no_measured_rate" in r for r in rep["reasons"])


def test_idle_family_with_no_rate_does_not_fail_the_gate(monkeypatch):
    """An unmeasured family with zero calls is honest: there is nothing to price."""
    monkeypatch.setattr(U.G, "threshold", lambda *a, **k: 1.0)
    r = _rates()
    r["resolver"]["per_call_usd"] = None
    monkeypatch.setattr(U, "_rates", lambda: r)
    rep = U.dry_run(plan=_plan(**{"1_mds_by_sha": 5}))
    assert rep["pass"] is True


def test_cap_exceeded_reason_names_the_numbers(monkeypatch):
    monkeypatch.setattr(U, "_rates", lambda: _rates(regression=0.05))
    monkeypatch.setattr(U.G, "threshold", lambda *a, **k: 1.0)
    rep = U.dry_run(plan=_plan(**{"6_regression_subset": 40}))
    assert rep["pass"] is False
    assert any("exceeds cap" in r for r in rep["reasons"])


def test_dry_run_spends_nothing(monkeypatch):
    monkeypatch.setattr(U, "_rates", lambda: _rates())
    monkeypatch.setattr(U.G, "threshold", lambda *a, **k: 1.0)
    rep = U.dry_run(plan=_plan(**{"1_mds_by_sha": 10}))
    assert rep["spent_usd"] == 0.0


def test_gate_key_matches_the_frozen_gates_file():
    """The cap key must be the frozen one; nothing here may invent a threshold."""
    assert U.COST_KEY == "weekly_dry_run_cost_usd_max"
    assert U.PHASE == "P8"


def test_unmeasured_projection_renders_unmeasured_never_zero(monkeypatch):
    monkeypatch.setattr(U.G, "threshold", lambda *a, **k: 1.0)
    bad = _rates()
    bad["extraction"]["per_call_usd"] = None
    monkeypatch.setattr(U, "_rates", lambda: bad)
    rep = U.dry_run(plan=_plan(**{"1_mds_by_sha": 1}))
    assert rep["projected_cost_fmt"] is None


# ------------------------------------------------------------------ step 2: series freshness
def test_plan_update_does_not_query_a_nonexistent_created_at_column(monkeypatch):
    """Defect 60: `series` has no `created_at`; the plan must read observation.ingested_at."""
    seen: list[str] = []

    class FakeCon:
        def execute(self, sql, *a, **k):
            seen.append(sql)
            if "information_schema.columns" in sql:
                return type("C", (), {"fetchall": lambda self: [("sha256",)]})()
            return type("C", (), {"fetchone": lambda self: (0,) if "count" in sql else None})()

        def close(self):
            pass

    monkeypatch.setattr(U.T, "connect", lambda **k: FakeCon())
    monkeypatch.setattr(U, "_recent_mds", lambda *a, **k: [])
    monkeypatch.setattr(U, "_known_shas", lambda: set())
    monkeypatch.setattr(U, "_regression_size", lambda: 30)
    plan = U.plan_update(14)
    joined = " ".join(seen)
    assert "series WHERE created_at" not in joined
    assert "ingested_at" in joined
    assert plan["regression_subset_questions"] == 30
    assert plan["steps"]["6_regression_subset"] == 30
    assert "unreadable" not in plan["series_source_note"]


# ------------------------------------------------------------------ CI wiring (Defect 64 class)
def _fake_plan_env(monkeypatch):
    monkeypatch.setattr(U.T, "connect", lambda **k: type("C", (), {
        "execute": lambda self, *a, **k: type("C", (), {
            "fetchall": lambda self: [("sha256",)],
            "fetchone": lambda self: (0,)})(),
        "close": lambda self: None})())
    monkeypatch.setattr(U, "_recent_mds", lambda *a, **k: [])
    monkeypatch.setattr(U, "_known_shas", lambda: set())
    monkeypatch.setattr(U, "_regression_size", lambda: 30)


def test_plan_out_writes_the_queued_work_list(monkeypatch, tmp_path):
    """PLAN 13.1: without a router key "the job only queues the work", so `--plan --out` must
    actually write the queue. An earlier `main` accepted `--out` and dropped it on this path."""
    _fake_plan_env(monkeypatch)
    dst = tmp_path / "p8_plan.json"
    assert U.main(["--plan", "--json", "--out", str(dst)]) == 0
    obj = json.loads(dst.read_text(encoding="utf-8"))
    assert obj["regression_subset_questions"] == 30


def test_main_refuses_no_noop_it_actually_plans(monkeypatch):
    """`main()` with no flags defaults to the plan (read-only), never to a paid path."""
    _fake_plan_env(monkeypatch)
    assert U.main([]) == 0


def test_gate_checker_accepts_a_pass_report(tmp_path):
    import check_p8_gate as C
    p = tmp_path / "dry.json"
    p.write_text(json.dumps({"pass": True, "gate_key": "weekly_dry_run_cost_usd_max",
                             "gate_value": 1.0, "projected_cost_fmt": "$0.1862"}), encoding="utf-8")
    assert C.main([str(p)]) == 0


def test_gate_checker_fails_closed_on_a_missing_report(tmp_path):
    import check_p8_gate as C
    assert C.main([str(tmp_path / "absent.json")]) == 1


def test_gate_checker_fails_on_a_failed_report(tmp_path):
    import check_p8_gate as C
    p = tmp_path / "dry.json"
    p.write_text(json.dumps({"pass": False, "gate_key": "weekly_dry_run_cost_usd_max",
                             "reasons": ["cap exceeded"]}), encoding="utf-8")
    assert C.main([str(p)]) == 1


def test_gate_checker_rejects_a_substituted_gate_key(tmp_path):
    """A report that passes a different gate's key must not be accepted as P8 evidence."""
    import check_p8_gate as C
    p = tmp_path / "dry.json"
    p.write_text(json.dumps({"pass": True, "gate_key": "faithfulness"}), encoding="utf-8")
    assert C.main([str(p)]) == 1
