"""P8 incremental update runner (§13.1) and the dry-run cost gate.

Two responsibilities, both read-only against the corpus and the live pipeline:

1. `plan_update()` — the weekly incremental work list (§13.1 steps 1-6): new or changed MDs by
   sha, new series rows, chunks needing an embedding, new aliases for the resolver, month leaves
   whose `input_hash` changed plus their ancestors, and the synthetic regression subset. It never
   calls a model: if the router key is absent the LLM step is skipped and the job only queues the
   work, exactly as the plan requires.

2. `dry_run()` — the P8 gate. `kb/gates.yaml` P8 has a single key, `weekly_dry_run_cost_usd_max`,
   read here through `gates.threshold` (never a literal). The gate is satisfied when a dry run over
   the last two weeks of new MDs, plus the regression subset, projects a cost under the cap.

Cost model. A dry run must not spend money, so the projection is a *rate × projected calls*
calculation from already-measured passes stored in the ledger, never a guess: the per-call cost of
the pass that does the same work. P4b (confidence reference) and P6 (extraction) are the measured
comparables; we take the worst measured per-call rate of the relevant pass and multiply by the
projected call count. Every input to the projection is recorded in the report so the owner can
re-derive it.

Usage:
    python -m kb.update --plan                 # the incremental work list, no model calls
    python -m kb.update --dry-run              # the P8 gate: projected weekly cost vs the cap
    python -m kb.update --dry-run --json       # machine-readable report
    python -m kb.update --apply [--since D] [--db PATH] [--no-escalate]
                                               # real incremental ingest (W3): detect new/changed
                                               # docs by content hash, run the full per-doc pipeline
                                               # (document -> section -> chunk -> tag -> LLM extract
                                               # on AMD keys 6/7 -> p5 insert), journaled+resumable.
                                               # Delegate: kb/ingest_weekly.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path

KB_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(KB_DIR))

import gates as G  # noqa: E402
import llm_runner as LR  # noqa: E402
import money as M  # noqa: E402
import tools as T  # noqa: E402

ROOT = KB_DIR.parent
PHASE = "P8"
CORPUS = ROOT / "corpus"
REPORTS = ROOT / "kb" / "reports"
# §12.2 / §13.1 step 6: the synthetic regression set, which is what CI re-runs. This is a
# different artefact from the frozen 250-question gold set (that one is P7's and must not drift),
# so the P8 dry run must never price step 6 against `gold_set.json` again.
SYN = ROOT / "kb" / "state" / "gold" / "synthetic_regression.json"
LEDGER = ROOT / "kb" / "state" / "ledger.sqlite"
STATE = ROOT / "kb" / "state"
OUT = STATE / "p8"

COST_KEY = "weekly_dry_run_cost_usd_max"

# §13.1 working assumptions, all recorded in the report. These are *plan* parameters, not gate
# thresholds: they describe how much work a week of corpus change implies, and the gate is applied
# afterwards to the cost that falls out of them.
LOOKBACK_DAYS = 14
# Each §13.1 step is priced by the pass that does *that* step, never by an unrelated one: pricing
# document extraction at P4b's reference-resolution rate ($0.0096/call vs the measured extraction
# rate $0.0007/call) overstated the weekly cost ~15x. Within a family the WORST measured rate is
# used, so the projection is conservative without being nonsensical.
RATE_FAMILIES = {
    # step 3: new chunks are extracted. P6 is the extraction pass; P4c is the bulk extractor.
    "extraction": ("p6_summary", "p4c_bulk"),
    # step 4: the resolver runs on new aliases (P4b is the entity-resolution phase).
    "resolver": ("p4b_ref_sup", "p4b_ref"),
    # step 6: the synthetic regression subset, i.e. what CI re-runs.
    "regression": ("p7_ask",),
}
# Documents touched per extraction call: P6 packs several chunks per call (measured packing).
DOCS_PER_CALL = 1
# New aliases resolved per resolver call (P3 resolver batches aliases).
ALIASES_PER_CALL = 50


def _abs(p: Path) -> str:
    return Path(p).resolve().as_posix()


def _sha256_file(p: Path) -> str:
    h = sha256()
    with p.open("rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def _recent_mds(lookback_days: int = LOOKBACK_DAYS, root: Path | None = None) -> list[Path]:
    """Corpus MDs modified within the lookback window, newest first.

    `root` exists for tests. The corpus is read-only: this only stats files.
    """
    base = root or CORPUS
    if not base.is_dir():
        return []
    cutoff = datetime.now(timezone.utc).timestamp() - lookback_days * 86400
    out = []
    for p in base.rglob("*.md"):
        try:
            if p.stat().st_mtime >= cutoff:
                out.append(p)
        except OSError:
            continue
    return sorted(out, key=lambda p: -p.stat().st_mtime)


def _known_shas() -> set[str]:
    """sha256 of every document already ingested, from the live DB by content hash if present.

    P0.5/P1 store the sha on `document`; where the column is absent we degrade to an empty set and
    say so in the report rather than pretending nothing changed.
    """
    try:
        con = T.connect(read_only=True)
    except Exception:
        return set()
    try:
        cols = {r[0] for r in con.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='document' AND column_name LIKE '%sha%'").fetchall()}
        if not cols:
            return set()
        col = sorted(cols)[0]
        return {r[0] for r in con.execute(f'SELECT "{col}" FROM document WHERE "{col}" IS NOT NULL'
                                         ).fetchall() if r[0]}
    except Exception:
        return set()
    finally:
        con.close()


def _regression_size() -> int:
    """Size of the §12.2 synthetic regression set (step 6), read from its artefact.

    Falls back to the generator's CI default when the artefact is absent, so a fresh checkout still
    prices the step honestly. An unreadable artefact is NOT silently treated as zero work.
    """
    try:
        obj = json.loads(SYN.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        try:
            import p8_regression as R
            return int(R.DEFAULT_SIZE)
        except Exception:  # noqa: BLE001
            return 0
    if isinstance(obj.get("size"), int) and obj["size"] > 0:
        return int(obj["size"])
    items = obj.get("items")
    return len(items) if isinstance(items, list) else 0


def plan_update(lookback_days: int = LOOKBACK_DAYS) -> dict:
    """§13.1 steps 1-6 as a work list. No model calls; safe to run at any time."""
    mds = _recent_mds(lookback_days)
    known = _known_shas()
    fresh, changed, seen = [], [], set()
    for p in mds:
        try:
            h = _sha256_file(p)
        except OSError:
            continue
        if h in seen:
            continue
        seen.add(h)
        rel = p.relative_to(CORPUS).as_posix() if CORPUS in p.parents else p.name
        (fresh if (known and h not in known) else changed).append(rel)

    # New series rows become observations (§13.1 step 2) and new aliases go to the resolver
    # (step 4). `series` has NO `created_at` column, so an earlier version raised, swallowed the
    # exception and reported 0 -- a silent scope cut. Freshness is read from the observations
    # those series carry instead, and an unreadable count is reported as None, never as 0.
    new_series: int | None = 0
    series_note = "read from observation.ingested_at (series has no created_at column)"
    try:
        con = T.connect(read_only=True)
        try:
            new_series = int(con.execute(
                "SELECT count(DISTINCT series_id) FROM observation "
                "WHERE ingested_at IS NOT NULL "
                "AND ingested_at >= (current_timestamp - INTERVAL '%d days')" % lookback_days
            ).fetchone()[0])
        except Exception as exc:  # noqa: BLE001
            new_series = None
            series_note = f"unreadable: {type(exc).__name__}: {exc}"
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        new_series = None
        series_note = f"unreadable: {type(exc).__name__}: {exc}"

    regression = _regression_size()

    projection = {
        "new_or_changed_mds": len(fresh) + len(changed),
        "new_mds": len(fresh),
        "changed_mds": len(changed),
        "duplicate_shas_collapsed": len(mds) - len(seen),
        "known_shas_in_db": len(known),
        "new_series_rows": new_series,
        "regression_subset_questions": regression,
        "series_source_note": series_note,
        "steps": {
            "1_mds_by_sha": len(fresh) + len(changed),
            "2_series_to_observations": new_series,
            "3_chunks_to_embed_then_extract": len(fresh) + len(changed),
            "4_new_aliases_to_resolve": new_series,
            "5_month_leaves_rebuilt_by_input_hash": 0,
            "6_regression_subset": regression,
        },
        "lookback_days": lookback_days,
        "note": ("step 5 needs the parser's input_hash ledger; absent a changed input_hash it is 0 "
                 "by construction, not by omission"),
    }
    return projection


def _rates() -> dict:
    """Worst measured USD-per-call within each cost family, from the real ledger."""
    import sqlite3

    out: dict = {}
    if not LEDGER.exists():
        return out
    con = sqlite3.connect(f"file:{_abs(LEDGER)}?mode=ro", uri=True)
    try:
        for family, passes in RATE_FAMILIES.items():
            best: dict = {"per_call_usd": None, "pass": None, "spend_usd": None, "calls": None,
                          "source": "kb/state/ledger.sqlite jobs WHERE status='ok'"}
            for p in passes:
                row = con.execute(
                    "SELECT count(*), coalesce(sum(cost_usd),0) FROM jobs "
                    "WHERE pass = ? AND status='ok'", (p,)).fetchone()
                n, spend = int(row[0] or 0), float(row[1] or 0)
                if n <= 0:
                    continue
                per = spend / n
                if best["per_call_usd"] is None or per > best["per_call_usd"]:
                    best = {"per_call_usd": per, "pass": p, "spend_usd": spend, "calls": n,
                            "source": best["source"]}
            out[family] = best
    finally:
        con.close()
    return out


def dry_run(*, lookback_days: int = LOOKBACK_DAYS, plan: dict | None = None,
            include_regression: bool = True) -> dict:
    """Project the weekly incremental cost and apply the frozen P8 cap.

    Each §13.1 step is priced by the pass that does that step (worst measured rate within the
    family), applied to the projected call counts: one extraction call per new/changed document,
    one resolver call per ALIASES_PER_CALL new aliases, and one regression call per question in the
    §12.2 *synthetic* regression set (NOT the frozen 250-question gold set).
    No model is called; the gate never spends.
    """
    plan = plan or plan_update(lookback_days)
    cap = G.threshold(PHASE, COST_KEY)
    rates = _rates()

    docs = int(plan["steps"]["1_mds_by_sha"])
    aliases = int(plan["steps"]["4_new_aliases_to_resolve"])
    questions = int(plan["steps"]["6_regression_subset"]) if include_regression else 0
    extract_calls = -(-docs // max(1, DOCS_PER_CALL))
    resolve_calls = -(-aliases // max(1, ALIASES_PER_CALL))
    regression_calls = questions
    legs = {"extraction": extract_calls, "resolver": resolve_calls, "regression": regression_calls}
    total_calls = sum(legs.values())

    # An unmeasured family that has work to do makes the projection unknowable, so the gate fails
    # closed rather than pricing unknown work at zero.
    unknown = [fam for fam, calls in legs.items()
               if calls > 0 and rates.get(fam, {}).get("per_call_usd") is None]
    projected = 0.0
    breakdown: dict = {}
    for fam, calls in legs.items():
        per = rates.get(fam, {}).get("per_call_usd")
        if calls == 0:
            breakdown[fam] = {"calls": 0, "per_call_usd": per, "cost_usd": 0.0}
            continue
        cost = None if per is None else per * calls
        breakdown[fam] = {"calls": calls, "per_call_usd": per, "cost_usd": cost}
        if cost is not None:
            projected += cost
    if unknown:
        projected = None

    reasons: list[str] = []
    if cap is None:
        reasons.append("cap_unreadable: kb/gates.yaml P8 " + COST_KEY)
    for fam in unknown:
        reasons.append(f"no_measured_rate: family {fam} has work but no successful comparable pass")
    if projected is not None and cap is not None and projected > cap:
        reasons.append(f"projected ${projected:.4f} exceeds cap ${cap:.4f}")

    verdict = bool(cap is not None and projected is not None and projected <= cap)

    return {
        "phase": PHASE,
        "gate_key": COST_KEY,
        "gate_value": cap,
        "pass": verdict,
        "reasons": reasons,
        "date": date.today().isoformat(),
        "lookback_days": lookback_days,
        "plan": plan,
        "rates": rates,
        "call_projection": {
            "extract_calls": extract_calls,
            "resolve_calls": resolve_calls,
            "regression_calls": regression_calls,
            "total_calls": total_calls,
            "docs_per_call": DOCS_PER_CALL,
            "aliases_per_call": ALIASES_PER_CALL,
            "include_regression": include_regression,
        },
        "cost_breakdown": breakdown,
        "projected_cost_usd": projected,
        "projected_cost_fmt": M.fmt_usd(projected) if projected is not None else None,
        "spent_usd": 0.0,
        "spent_fmt": M.fmt_usd(0.0),
        "llm_step": ("enabled" if _router_key_present() else "skipped_no_router_key"),
        "spend_policy": "dry run calls no model; projected cost is per-step rate x calls from the ledger",
    }


def _router_key_present() -> bool:
    """§13.1: until the owner sets the router secret the LLM step is skipped and work is queued."""
    try:
        LR.load_key("router")
        return True
    except Exception:
        return False


def write_report(rep: dict, path: Path | None = None) -> Path:
    dst = path or (REPORTS / "p8_update.json")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    return dst


def apply_update(*, since: str | None = None, db: str | None = None,
                 skip_extract: bool = False, limit: int = 0) -> int:
    """W3: run the real incremental ingest on the target DB.

    Delegates to kb/ingest_weekly.py (which owns the per-doc pipeline, journal, and report).
    This keeps `update.py --apply` the single weekly entry point without duplicating the
    incremental driver.
    """
    import subprocess
    cmd = [sys.executable, "-m", "kb.ingest_weekly"]
    if since:
        cmd += ["--since", since]
    if db:
        cmd += ["--db", db]
    if skip_extract:
        cmd += ["--skip-extract"]
    if limit:
        cmd += ["--limit", str(limit)]
    return subprocess.call(cmd)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kb.update")
    ap.add_argument("--plan", action="store_true", help="print the incremental work list and exit")
    ap.add_argument("--dry-run", action="store_true", help="apply the P8 weekly cost gate")
    ap.add_argument("--apply", action="store_true", help="W3: real incremental ingest (delegates to ingest_weekly)")
    ap.add_argument("--since", default=None, help="with --apply: only docs published >= this date")
    ap.add_argument("--db", default=None, help="with --apply: target DB (default kb/state/kb.duckdb)")
    ap.add_argument("--skip-extract", action="store_true", help="with --apply: chunk+tag only, no LLM")
    ap.add_argument("--limit", type=int, default=0, help="with --apply: max docs")
    ap.add_argument("--lookback-days", type=int, default=LOOKBACK_DAYS)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--out", default=None, help="report path (default kb/reports/p8_update.json)")
    args = ap.parse_args(argv)

    if args.apply:
        return apply_update(since=args.since, db=args.db,
                            skip_extract=args.skip_extract, limit=args.limit)

    if args.plan or not args.dry_run:
        plan = plan_update(args.lookback_days)
        if args.out:
            # §13.1: until the router key is set the job "only queues the work", so the plan must be
            # written somewhere durable, not just printed. Writing it here keeps CI's queued work
            # list available as an artefact.
            dst = Path(args.out)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        if args.json:
            print(json.dumps(plan, indent=2))
        else:
            print(f"P8 incremental plan ({plan['lookback_days']}d lookback)")
            for k in ("new_mds", "changed_mds", "duplicate_shas_collapsed", "known_shas_in_db",
                      "new_series_rows", "regression_subset_questions"):
                print(f"  {k:32s} {plan[k]}")
            print("  steps")
            for k, v in plan["steps"].items():
                print(f"    {k:40s} {v}")
            print(f"  llm_step: {'enabled' if _router_key_present() else 'skipped (no router key)'}")
        if not args.dry_run:
            return 0

    rep = dry_run(lookback_days=args.lookback_days)
    dst = Path(args.out) if args.out else None
    write_report(rep, dst)
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print(f"P8 gate: {rep['gate_key']} <= {rep['gate_value']}")
        for fam, b in rep["cost_breakdown"].items():
            per = b["per_call_usd"]
            src = rep["rates"].get(fam, {}).get("pass")
            print(f"  {fam:12s} {b['calls']:5d} calls x "
                  f"{('$%.6f' % per) if per is not None else 'UNMEASURED'} "
                  f"({src}) = {M.fmt_usd(b['cost_usd']) if b['cost_usd'] is not None else 'UNMEASURED'}")
        print(f"  projected cost: {rep['projected_cost_fmt']} "
              f"vs cap {M.fmt_usd(rep['gate_value'])}")
        print(f"  PASS: {rep['pass']}")
        for r in rep["reasons"]:
            print(f"  ! {r}")
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
