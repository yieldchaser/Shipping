#!/usr/bin/env python3
"""Rebuild data/reference/benchmark_core_fleet.json: the ships the daily Signal Ocean sync tracks.

Pareto sample: as few ships as possible that still read each market well.
- One request per sector per day (owner rule), <= 2,000 ships each: 4 requests in the 10:00 run.
- In-service ships only (Signal orderBookStatusID 7). The old list carried ~550 scrapped hulls
  (status 8) and ~250 LNG/LPG ships still on order, which return no position.
- Per class, a fixed panel (same ships every day, so day-to-day changes are real moves, not
  sample noise) drawn proportionally across size terciles x build era, so the panel mirrors
  the class fleet. Ships already in the old list are kept first, for continuity of history.
- Small classes are taken whole (LR2, LR1: Signal tags the product tankers currently trading
  clean as currentVesselSubTypeID 2; LR2 = Aframax-size, LR1 = Panamax-size).

Panel size: ~400 ships per class gives a daily laden share within about +/-5 pp (95%) and much
tighter day-to-day change, because the same ships are compared.

    python scripts/acquire/build_benchmark_fleet.py            # write the file
    python scripts/acquire/build_benchmark_fleet.py --dry-run  # print the plan only
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GEO = REPO / "data" / "geospatial"
OUT = REPO / "data" / "reference" / "benchmark_core_fleet.json"
IN_SERVICE = 7
CALL_CAP = 2000     # ships per request
MAX_CALLS = 1       # owner rule 2026-12-08: ONE request per sector, all in the 10:00 IST run (4 a day)

# sector -> (registry file, type header, [(label, signal class, subtype or None, quota or None=all)])
PLAN = {
    "dry_bulk": ("signal_vessels_dry_bulk.json", "3", [
        ("VLOC", "VLOC", None, 200),
        ("Capesize", "Capesize", None, 500),
        ("Post Panamax", "Post Panamax", None, 150),
        ("Panamax", "Panamax", None, 400),
        ("Supramax", "Supramax", None, 400),
        ("Handysize", "Handysize", None, 350),
    ]),
    "tankers": ("signal_vessels_tankers.json", "1", [
        ("VLCC", "VLCC", None, 550),
        ("Suezmax", "Suezmax", None, 400),
        ("Aframax", "Aframax", 1, 350),     # crude / dirty Aframax
        ("LR2", "Aframax", 2, None),        # Aframax-size trading clean: all
        ("LR1", "Panamax", 2, None),        # Panamax-size trading clean: all
        ("MR2", "MR2", 2, 270),             # clean MR2
    ]),
    "lng": ("signal_vessels_lng.json", "5", [
        ("LNG", None, None, None),          # whole in-service fleet fits one request
    ]),
    "lpg": ("signal_vessels_lpg.json", "6", [
        ("VLGC", "VLGC", None, None),
        ("Midsize/LGC", "Midsize/LGC", None, None),
        ("Handy", "Handy", None, None),
    ]),
}


def _rank(imo: int) -> str:
    """Deterministic pseudo-random order (stable across runs and machines)."""
    return hashlib.sha256(str(imo).encode()).hexdigest()


def _era(y) -> str:
    y = y or 0
    return "pre2010" if y < 2010 else ("2010-17" if y < 2018 else "2018+")


def stratified(pool: list[dict], quota: int | None, keep: set[int]) -> list[dict]:
    if quota is None or quota >= len(pool):
        return list(pool)
    dwts = sorted(v.get("deadweight") or 0 for v in pool)
    t1, t2 = dwts[len(dwts) // 3], dwts[2 * len(dwts) // 3]
    strata: dict[tuple, list] = defaultdict(list)
    for v in pool:
        d = v.get("deadweight") or 0
        strata[(0 if d < t1 else 1 if d < t2 else 2, _era(v.get("yearBuilt")))].append(v)
    # proportional allocation, largest remainders
    raw = {k: quota * len(s) / len(pool) for k, s in strata.items()}
    alloc = {k: int(r) for k, r in raw.items()}
    for k in sorted(raw, key=lambda k: raw[k] - alloc[k], reverse=True)[: quota - sum(alloc.values())]:
        alloc[k] += 1
    out = []
    for k, s in strata.items():
        s.sort(key=lambda v: (v["imo"] not in keep, _rank(v["imo"])))   # old members first
        out.extend(s[: alloc[k]])
    return out


def build() -> dict:
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"sectors": {}}
    keep = {v["imo"] for s in old.get("sectors", {}).values() for v in s if v.get("imo")}
    sectors, meta_sectors = {}, {}
    for sector, (reg_file, hdr, classes) in PLAN.items():
        reg = json.loads((GEO / reg_file).read_text(encoding="utf-8"))
        live = [v for v in reg if v.get("imo") and v.get("orderBookStatusID") == IN_SERVICE]
        picked, sub = [], {}
        for label, cls, subtype, quota in classes:
            pool = [v for v in live if (cls is None or v.get("vesselClass") == cls)
                    and (subtype is None or v.get("currentVesselSubTypeID") == subtype)]
            got = stratified(pool, quota, keep)
            sub[label] = {"tracked": len(got), "in_service_fleet": len(pool)}
            picked += [{"imo": v["imo"], "name": v.get("vesselName"), "class": label,
                        "dwt": v.get("deadweight"), "built": v.get("yearBuilt"),
                        "operator": v.get("companyName")} for v in got]
        assert len(picked) <= CALL_CAP * MAX_CALLS, f"{sector}: {len(picked)} ships > {MAX_CALLS} requests"
        sectors[sector] = picked
        meta_sectors[sector] = {"count": len(picked), "type_header": hdr, "classes": sub}
    total = sum(len(v) for v in sectors.values())
    kept = sum(1 for s in sectors.values() for v in s if v["imo"] in keep)
    return {"metadata": {
        "title": f"Benchmark fleet ({total:,} in-service hulls, stratified panel)",
        "description": "Pareto panel per class: in-service ships only, proportional across size terciles "
                       "x build era, one request per sector. Built by scripts/acquire/build_benchmark_fleet.py.",
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "registries_from": {f: datetime.fromtimestamp((GEO / f).stat().st_mtime, timezone.utc).date().isoformat()
                            for f, _, _ in PLAN.values()},
        "total_hulls": total, "kept_from_previous": kept, "sectors": meta_sectors},
        "sectors": sectors}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    new = build()
    m = new["metadata"]
    print(f"{m['total_hulls']:,} hulls; {m['kept_from_previous']:,} kept from the previous list")
    for s, d in m["sectors"].items():
        print(f"  {s:9s} {d['count']:5d}  " + ", ".join(f"{k} {v['tracked']}/{v['in_service_fleet']}" for k, v in d["classes"].items()))
    if not a.dry_run:
        OUT.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        print("wrote", OUT.relative_to(REPO))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
