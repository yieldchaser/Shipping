#!/usr/bin/env python3
"""End-to-end ingest freshness audit: is the whole pipeline working, per publisher?

For every publisher in the corpus registry this checks each pipeline stage a fresh issue must
flow through before it is usable downstream, and prints/serializes a red/green panel:

    fetched   newest raw issue (PDF/HTML) is within the publisher's cadence
    parsed    newest parsed MD exists on disk and tracks the newest raw issue
    tables    if the publisher is a tables source, the newest MD has its tables sidecar
    series    every series the join gate owns for this publisher is current (series_freshness)

The point is a single panel that says WHERE a publisher's chain is broken, not to re-invent the
per-stage thresholds: `fetched`/`parsed` reuse scripts/audit/registry_facts (the corpus dashboard's
own logic) and `series` reuses scripts/verify/series_freshness (the auto-join gate) verbatim. This
script only composes them and adds a `tables` check between parsed and series.

Design notes that keep it honest:
  * `parsed` globs the publisher's md_dir directly. The registry splits shared MD dirs by the MD's
    `source_file` prefix; a Clarksons issue downloaded via the Hellenic shipbuilding channel is
    attributed to the superseded entry and makes `broker_clarksons` look PARSE BEHIND while the MD
    is right there on disk. Globbing the dir proves the MD exists and avoids that false red.
  * `tables` is N/A (green) for text-only publishers (Baltic, Breakwave, Drewry opinions, Signal,
    SEC filings, Fearnleys Broker Voice, ISM, books): most of their MDs legitimately have no sidecar.
    It gates only publishers whose MDs are >=80% tables-backed, so a dropped sidecar on a real
    tables source fails loudly.
  * `series` uses the series->publisher mapping in series_freshness.SOURCES; series a publisher does
    not own (e.g. the standalone commodity joins) are covered by check_data_freshness.py instead.

Output: data/audit/e2e_freshness.json (one row per publisher, one entry per stage).
Exit 1 when any publisher's fetched -> parsed -> series chain is RED, so CI fails on a silent gap.

    python scripts/verify/e2e_freshness.py               # audit all publishers, exit 1 on RED
    python scripts/verify/e2e_freshness.py --json-only   # write JSON, never fail
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "data" / "audit"
AUDIT.mkdir(parents=True, exist_ok=True)
OUT = AUDIT / "e2e_freshness.json"

sys.path.insert(0, str(ROOT / "scripts" / "audit"))
sys.path.insert(0, str(ROOT / "scripts" / "verify"))
from generate_cadence_audit import (REGISTRY_DATA, _load_untracked_inventory_paths,
                                    parse_date_from_filename)  # noqa: E402
import registry_facts                                        # noqa: E402
import series_freshness as sf                                # noqa: E402

TODAY = dt.date.today()
MD_ROOT = ROOT / "data" / "extracted" / "md"
PIPE_ROW = re.compile(r"^\|.+\|", re.M)

# publishers whose cadence is not a fixed interval: exempt from the fetched lag gate
NO_LAG_GATE = {"companies_sec_filings", "maritime_books", "breakwave", "broker_fearnleys_voice"}
# a source is a "tables source" (and so tables-gated) when this share of its recent MDs print a table.
# 0.80 keeps only the fixed-layout broker reports (every issue prints the same table); filing sources
# (SEC EDGAR ~62%) and commentary-heavy feeds legitimately vary, so they are not tables-gated.
TABLES_SOURCE_MIN = 0.80


def _state(good: bool, detail: str, extra: str = "") -> dict:
    return {"state": "GREEN" if good else "RED", "detail": detail, "extra": extra}


def _no_parse_stage(e: dict) -> bool:
    """Sources with no MD parse stage: reference material, superseded channels, series-only feeds.

    PPA (series_date_csv) writes a commodity CSV and no MDs; the books corpus is static reference;
    the Hellenic shipbuilding channel is superseded by corpus/01-brokers/clarksons.
    """
    return bool(e.get("series_date_csv")) or e.get("frequency", "").startswith("Static") \
        or bool(e.get("superseded_by")) or e["category_id"] == "maritime_books"


def _md_dir_rel(entry: dict) -> str:
    """The publisher's MD dir relative to data/extracted/md (matches series_freshness.SOURCES)."""
    md = (entry.get("md_dir") or "").replace("\\", "/")
    return md.split("data/extracted/md/", 1)[-1].strip("/")


def _newest_md(mdd: Path) -> str | None:
    """Newest issue date across the publisher's MDs, read straight off disk (no source split).

    md_date() is series_freshness's filename/frontmatter reader, so the two gates agree on dates.
    """
    if not mdd.is_dir():
        return None
    dates = []
    for p in mdd.rglob("*.md"):
        if p.name.startswith("_") or p.name.upper().startswith("README"):
            continue
        d = sf.md_date(p)
        if d:
            dates.append(d)
    return max(dates) if dates else None


def _newest_md_path(mdd: Path) -> Path | None:
    if not mdd.is_dir():
        return None
    mds = [p for p in mdd.rglob("*.md")
           if not p.name.startswith("_") and not p.name.upper().startswith("README")]
    return max(mds, key=lambda p: (sf.md_date(p) or "", p.stat().st_mtime)) if mds else None


def _table_prevalence(mdd: Path, n: int = 40) -> tuple[float, int]:
    """Share of the `n` most recent MDs whose text contains a markdown pipe table.

    Sidecar presence is not usable in CI: data/extracted/md/hellenic/**/*.tables.json is gitignored,
    so a fresh checkout never has them (a sidecar-based gate would false-red VesselsValue every run).
    Whether the rendered MD text contains a table is the CI-stable signal for a tables source.
    """
    if not mdd.is_dir():
        return 0.0, 0
    mds = [p for p in mdd.rglob("*.md")
           if not p.name.startswith("_") and not p.name.upper().startswith("README")]
    recent = sorted(mds, key=lambda p: (sf.md_date(p) or "", p.stat().st_mtime), reverse=True)[:n]
    if not recent:
        return 0.0, 0
    with_table = 0
    for p in recent:
        try:
            head = p.read_text(encoding="utf-8", errors="ignore")[:40000]
        except OSError:
            continue
        if PIPE_ROW.search(head):
            with_table += 1
    return with_table / len(recent), len(recent)


# ----------------------------------------------------------------- stages
def _fetch_state(e: dict, f: dict) -> dict:
    freq = e.get("frequency", "Weekly")
    if e.get("superseded_by"):
        return _state(True, f"superseded by {e['superseded_by']}", "exempt")
    if freq.startswith("Static"):
        return _state(True, "reference material", "exempt")
    if freq.startswith("Discontinued"):
        newest = f.get("latest_raw_date", "") or f.get("latest_md_date", "")
        lag = (TODAY - dt.date.fromisoformat(newest)).days if newest else 0
        return _state(True, f"discontinued upstream after {newest or 'n/a'} ({lag}d)", freq)
    if e["category_id"] in NO_LAG_GATE:
        return _state(True, "no fixed-cadence gate", freq)
    # series-only feeds: the scraper writes a data CSV and no MDs, so its freshness is the series date
    if e.get("series_date_csv"):
        sd = f.get("latest_series_date", "")
        if not sd:
            return _state(False, "series feed has no dated rows", "fetched")
        lag = (TODAY - dt.date.fromisoformat(sd)).days
        gap = registry_facts.ALLOWED_GAP.get(freq, 10)
        return _state(lag <= 2 * gap, f"series newest {sd} ({lag}d)", f"cadence {freq}")
    raw = f.get("latest_raw_date", "")
    md = f.get("latest_md_date", "")
    newest = raw or md
    if not newest:
        return _state(False, "no dated issues", "fetched")
    lag = (TODAY - dt.date.fromisoformat(newest)).days
    gap = registry_facts.ALLOWED_GAP.get(freq, 10)
    kind = "raw" if raw else "MD (native-MD source)"
    if lag <= gap:
        return _state(True, f"newest {kind} {newest} ({lag}d)", f"cadence {freq}")
    if lag <= 2 * gap:
        return _state(True, f"newest {kind} {newest} ({lag}d, due)", f"cadence {freq}")
    return _state(False, f"newest {kind} {newest} ({lag}d)", f"cadence {freq}, stale")


def _parsed_state(e: dict, f: dict, md_newest: str | None) -> dict:
    if _no_parse_stage(e):
        return _state(True, "no MD parse stage (reference / superseded / series-only)", "exempt")
    if not (ROOT / (e.get("md_dir") or "")).is_dir():
        # native-MD sources keep MDs in the corpus folder; fall back to the registry date
        md_newest = md_newest or f.get("latest_md_date") or ""
    freq = e.get("frequency", "Weekly")
    md = md_newest or ""
    if not md:
        return _state(False, "no parsed MDs", "parsed")
    lag = (TODAY - dt.date.fromisoformat(md)).days
    gap = registry_facts.ALLOWED_GAP.get(freq, 10)
    raw = f.get("latest_raw_date", "")
    if freq.startswith("Discontinued"):
        if raw and dt.date.fromisoformat(md) < dt.date.fromisoformat(raw) - dt.timedelta(days=3):
            return _state(False, f"newest MD {md} lags raw {raw}", freq)
        return _state(True, f"newest MD {md} (discontinued upstream)", freq)
    # registry flags a gap (e.g. MDs attributed to a superseded sibling); the on-disk MD settles it
    if f.get("status", "").startswith("PARSE BEHIND") and raw:
        if dt.date.fromisoformat(md) >= dt.date.fromisoformat(raw) - dt.timedelta(days=3):
            return _state(True, f"newest MD {md} tracks raw {raw}", "registry attribution split")
    if lag > 2 * gap:
        return _state(False, f"newest MD {md} ({lag}d)", f"cadence {freq}")
    return _state(True, f"newest MD {md} ({lag}d)", f"cadence {freq}")


def _tables_state(e: dict, mdd: Path) -> dict:
    if _no_parse_stage(e):
        return _state(True, "no MD parse stage", "exempt")
    newest = _newest_md_path(mdd)
    if newest is None:
        return _state(True, "no MDs", "n/a")
    prev, n = _table_prevalence(mdd)
    if prev < TABLES_SOURCE_MIN:
        return _state(True, f"text-only source ({prev:.0%} of recent MDs print tables)",
                      f"{n} recent MDs, not tables-gated")
    try:
        head = newest.read_text(encoding="utf-8", errors="ignore")[:40000]
    except OSError:
        head = ""
    if PIPE_ROW.search(head):
        return _state(True, f"newest MD prints its tables ({prev:.0%} recent)",
                      f"{newest.name}, {n} recent MDs")
    return _state(False, f"newest MD has no table though {prev:.0%} of recent MDs do", newest.name)


def _series_state(e: dict, mapped: list[tuple]) -> dict:
    """mapped: [(name, newest_row, behind_days, verdict)] for series this publisher owns."""
    if not mapped:
        return _state(True, "no live series owned by this publisher", "external/commodity joins elsewhere")
    lagging = [m for m in mapped if m[3] == "LAGGING"]
    if lagging:
        det = "; ".join(f"{n} {b}d behind" for n, _, b, _ in lagging)
        return _state(False, f"{len(lagging)} series lagging: {det}", f"{len(mapped)} series")
    parts = [f"{n}: {d}" for n, d, _, _ in mapped[:4]]
    if len(mapped) > 4:
        parts.append(f"+{len(mapped) - 4} more")
    return _state(True, "; ".join(parts), f"{len(mapped)} series ok")


def _build_series_map() -> dict:
    """publisher md-dir-rel -> [(series_name, newest_row, behind, verdict)] using series_freshness."""
    out: dict[str, list] = {}
    for p in sorted(sf.SERIES.glob("*_series.csv")):
        name = p.stem
        folder, lag = sf.folder_for(name)
        if not folder:
            continue
        s_new = sf.series_newest(p)
        m_new = sf.md_newest(folder, name)
        if not (s_new and m_new):
            continue
        behind = (dt.date.fromisoformat(m_new) - dt.date.fromisoformat(s_new)).days
        if name in sf.CLOSED:
            verdict = "closed"
        elif name in sf.OCCASIONAL:
            verdict = "occasional"
        elif behind > lag:
            verdict = "LAGGING"
        else:
            verdict = "ok"
        out.setdefault(folder, []).append((name, s_new, behind, verdict))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-only", action="store_true", help="write JSON and exit 0 even if RED")
    args = ap.parse_args()

    facts = registry_facts.collect(ROOT, REGISTRY_DATA, _load_untracked_inventory_paths(),
                                   parse_date_from_filename, TODAY)
    series_map = _build_series_map()

    rows, n_red = [], 0
    for e in REGISTRY_DATA:
        cid = e["category_id"]
        f = facts.get(cid, {})
        mdd = ROOT / (e.get("md_dir") or "")
        stages = {
            "fetched": _fetch_state(e, f),
            "parsed": _parsed_state(e, f, _newest_md(mdd)),
            "tables": _tables_state(e, mdd),
            "series": _series_state(e, series_map.get(_md_dir_rel(e), [])),
        }
        gated = ("fetched", "parsed", "tables", "series")
        pub_red = any(stages[s]["state"] == "RED" for s in gated)
        if pub_red:
            n_red += 1
        rows.append({
            "publisher": e["publisher"],
            "category_id": cid,
            "frequency": e.get("frequency", ""),
            "status": f.get("status", ""),
            "days_ago": f.get("days_ago", ""),
            "latest_raw_date": f.get("latest_raw_date", ""),
            "latest_md_date": f.get("latest_md_date", ""),
            "stages": stages,
            "overall": "RED" if pub_red else "GREEN",
        })

    rows.sort(key=lambda r: (r["overall"] != "GREEN", r["publisher"]))
    payload = {"generated": TODAY.isoformat(), "red_publishers": n_red, "publishers": rows}
    OUT.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")

    hdr = f"{'publisher':40} {'fetched':7} {'parsed':7} {'tables':7} {'series':7} overall"
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        s = r["stages"]
        print(f"{r['publisher'][:40]:40} "
              f"{s['fetched']['state']:7} {s['parsed']['state']:7} "
              f"{s['tables']['state']:7} {s['series']['state']:7} {r['overall']:5}")
    print()
    if n_red:
        print(f"{n_red} publisher(s) RED — broken fetched -> parsed -> series chain:")
        for r in rows:
            if r["overall"] == "RED":
                red = [k for k in ("fetched", "parsed", "tables", "series")
                       if r["stages"][k]["state"] == "RED"]
                print(f"  - {r['publisher']}: " +
                      "; ".join(f"{k}: {r['stages'][k]['detail']}" for k in red))
        return 0 if args.json_only else 1
    print(f"all {len(rows)} publishers GREEN end to end")
    return 0


if __name__ == "__main__":
    sys.exit(main())
