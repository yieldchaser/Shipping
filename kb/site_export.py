"""Site_export: build the static "Research" data layer under data/kb_site/.

Deterministic build. Reads kb/state/kb.duckdb (read-only) and the P6 time tree
(kb/state/p6/index.json). No LLM calls. Every number is copied from a source row;
when a source row is missing the export says so (null + reason) or omits the item
(a fail-closed policy: write nothing rather than wrong data).

Exports (each is compact JSON with a `meta` block):
    data/kb_site/timeline.json            + data/kb_site/timeline/<segment>.json
    data/kb_site/scorecard.json
    data/kb_site/links.json
    data/kb_site/deals.json
    data/kb_site/broker_series.json       + data/kb_site/broker_series/<publisher>.json
    data/kb_site/kb_stats.json

Usage:
    python -m kb.site_export --all
    python -m kb.site_export --timeline --scorecard --links --deals --broker-series --stats
    python -m kb.site_export --all --validate  (re-validate already-built files)
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import duckdb

KB_DB = ROOT / "kb/state/kb.duckdb"
P6_INDEX = ROOT / "kb/state/p6/index.json"
OUT = ROOT / "data/kb_site"
SCHEMA_VERSION = "1.0.0"
MAX_GZ_MB = 2.0  # timeline target; enforced in validation


# --------------------------------------------------------------------------- db
def connect() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(KB_DB), read_only=True,
                          config={"memory_limit": "1GB", "threads": "2"})


def kb_through(con) -> str | None:
    """The last period the KB has real data for, as a date string.

    Uses observation.period_to and document/event publication dates — the event
    `occurred_to` column has outlier rows (1900..2060) that would otherwise make
    every future-dated forecast look resolved. The result is clamped to today
    (a forecast cannot resolve past the present).
    """
    import datetime as dt
    r = con.execute("""
        select max(m) from (
            select max(period_to) m from observation
            union all select max(published_at) m from document
            union all select max(published_at) m from event
        )""").fetchone()
    if not r or not r[0]:
        return None
    d = r[0]
    today = dt.date.today()
    return (min(d, today) if d.year <= today.year + 1 else today).isoformat()


def counts(con) -> dict:
    q = {
        "documents": "select count(*) from document",
        "chunks": "select count(*) from chunk",
        "claims": "select count(*) from claim",
        "events": "select count(*) from event",
        "entities": "select count(*) from entity",
        "series": "select count(*) from series",
        "observations": "select count(*) from observation",
        "transactions": "select count(*) from transaction",
        "links": "select count(*) from discovered_link",
    }
    return {k: con.execute(sql).fetchone()[0] for k, sql in q.items()}


def meta_block(con, source_counts: dict | None = None) -> dict:
    src = source_counts if source_counts is not None else counts(con)
    return {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "kb_through": kb_through(con),
        "source_counts": src,
        "schema_version": SCHEMA_VERSION,
    }


# ------------------------------------------------------------------------- p6
def load_p6() -> dict:
    with open(P6_INDEX, encoding="utf-8") as fh:
        return json.load(fh)


def p6_segments(idx: dict) -> list[str]:
    segs = {}
    for v in idx.values():
        segs[v.get("segment")] = segs.get(v.get("segment"), 0) + 1
    return sorted(segs, key=lambda s: -segs[s])


# ------------------------------------------------------------------- validation
def validate_against(schema: dict, obj) -> list[str]:
    """Minimal structural validation. Returns list of violations (empty = ok)."""
    errs: list[str] = []
    if "meta" not in obj:
        errs.append("missing meta block")
    else:
        m = obj["meta"]
        for k in ("built_at", "kb_through", "source_counts", "schema_version"):
            if k not in m:
                errs.append(f"meta.{k} missing")
    for k, spec in schema.items():
        if k == "meta":
            continue
        if k not in obj:
            errs.append(f"missing section {k}")
            continue
        val = obj[k]
        kind = spec.get("type")
        if kind == "array" and not isinstance(val, list):
            errs.append(f"{k}: expected array")
        elif kind == "dict" and not isinstance(val, dict):
            errs.append(f"{k}: expected dict")
        if spec.get("required") and isinstance(val, list) and not val:
            errs.append(f"{k}: empty but required")
    return errs


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, separators=(",", ":"))


def gz_size_mb(path: Path) -> float:
    raw = path.read_bytes()
    return len(gzip.compress(raw)) / (1024 * 1024)


def print_sizes(paths: list[Path], label: str) -> None:
    total = 0
    print(f"\n== {label} sizes (gzip) ==")
    for p in sorted(paths):
        if not p.exists():
            continue
        mb = gz_size_mb(p)
        total += mb
        print(f"  {str(p.relative_to(ROOT)):56} {mb:7.2f} MB")
    print(f"  {'total':56} {total:7.2f} MB")
    return total


# ------------------------------------------------------------------------ build
def build_all(validate: bool = False) -> int:
    t0 = time.time()
    # import here so --help works without duckdb on the path
    from kb.site_export_timeline import build_timeline
    from kb.site_export_scorecard import build_scorecard
    from kb.site_export_links import build_links
    from kb.site_export_deals import build_deals
    from kb.site_export_broker_series import build_broker_series
    from kb.site_export_stats import build_stats

    builders = [
        build_timeline,
        build_scorecard,
        build_links,
        build_deals,
        build_broker_series,
        build_stats,
    ]
    for b in builders:
        print(f"\n### {b.__name__}")
        b()
    print_sizes([p for p in OUT.rglob("*") if p.is_file()], "all exports")
    print(f"\nbuilt in {time.time() - t0:.1f}s")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--all", action="store_true", help="build every export")
    ap.add_argument("--timeline", action="store_true")
    ap.add_argument("--scorecard", action="store_true")
    ap.add_argument("--links", action="store_true")
    ap.add_argument("--deals", action="store_true")
    ap.add_argument("--broker-series", action="store_true")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--validate", action="store_true", help="validate built files")
    args = ap.parse_args(argv)

    if args.validate:
        from kb.site_export_timeline import validate_timeline
        from kb.site_export_scorecard import validate_scorecard
        from kb.site_export_links import validate_links
        from kb.site_export_deals import validate_deals
        from kb.site_export_broker_series import validate_broker_series
        from kb.site_export_stats import validate_stats

        ok = True
        for fn in (validate_timeline, validate_scorecard, validate_links,
                   validate_deals, validate_broker_series, validate_stats):
            errs = fn()
            if errs:
                ok = False
                print(f"{fn.__name__}: {errs}")
            else:
                print(f"{fn.__name__}: ok")
        return 0 if ok else 1

    if args.all or not any([args.timeline, args.scorecard, args.links,
                            args.deals, args.broker_series, args.stats]):
        return build_all()

    from kb.site_export_timeline import build_timeline
    from kb.site_export_scorecard import build_scorecard
    from kb.site_export_links import build_links
    from kb.site_export_deals import build_deals
    from kb.site_export_broker_series import build_broker_series
    from kb.site_export_stats import build_stats

    if args.timeline:
        build_timeline()
    if args.scorecard:
        build_scorecard()
    if args.links:
        build_links()
    if args.deals:
        build_deals()
    if args.broker_series:
        build_broker_series()
    if args.stats:
        build_stats()
    return 0


if __name__ == "__main__":
    sys.exit(main())
