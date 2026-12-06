"""Build every data file of the Intelligence tab in one pass (atomic order).

  units (scores_v2) -> pulse -> pillars + rates -> track record -> cycle score
  -> library -> ask -> today's call -> manifest

Run: python -m scripts.intel.build
Writes data/kb_site/{today_call,broker_pulse,cycle_score,track_record,
ask_playbook,library_digest,manifest}.json plus lazy files pulse_waves/*.json,
library_pub/*.json, search/*.json.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import pandas as pd

from scripts.intel import ask, cycle, library, pulse, rulebook, today, track, replay
from scripts.intel.common import SCHEMA_VERSION, SITE, utc_now, write_json

RATE_LABEL = {"capesize": "Capesize 180k T/C ($/day)", "panamax": "Panamax 75k T/C ($/day)", "supramax": "Supramax 58k T/C ($/day)", "handysize": "Baltic Handysize Index", "vlcc": "VLCC MEG–Far East (WS)", "suezmax": "Suezmax WAF–UKC (WS)", "aframax": "Aframax Caribs–USG (WS)", "mr_clean": "Baltic Clean Tanker Index", "lng": "LNG spot West ($/day)", "vlgc": "VLGC spot ($/day)", "container": "Drewry WCI composite ($/FEU)"}
LAZY_WAVE_KEYS = {"rate", "weeks", "spot", "outlook", "spread", "min", "max", "sigma", "p10", "p90", "seasonal",
                  "n_desks", "n_stmts", "anchor_spot", "per_desk", "rate_label"} | {f"{m}_ma{n}" for m in ("spot", "outlook", "spread") for n in (4, 8, 12)}


def pipeline_summary() -> dict | None:
    p = Path(SITE).parent / "audit" / "e2e_freshness.json"
    if not p.exists():
        return None
    d = json.load(open(p, encoding="utf-8"))
    ok = warn = red = sup = 0
    for x in d.get("publishers", []):
        blob = json.dumps(x).upper()
        ov = (x.get("overall") or "").upper()
        if "SUPERSEDED" in blob:
            sup += 1
        elif ov == "RED":
            red += 1
        elif ov != "GREEN" or any(k in blob for k in ("PARSE BEHIND", "\"DUE", " DUE ", "STALE")):
            warn += 1
        else:
            ok += 1
    return {"generated": d.get("generated"), "ok": ok, "warn": warn, "stale": red, "superseded": sup,
            "total": ok + warn + red + sup}


def main() -> int:
    t0 = time.time()
    units = pulse.load_units()
    pul, frames = pulse.build(units)
    print(f"[intel] pulse: {len(pul['waves'])} segments, as of {pul['as_of_week']} ({time.time() - t0:.0f}s)")
    from scripts.health import pillars as P
    pill = P.compute_all_pillars()
    rates = pill["rates"]
    trk = track.build(units, frames, rates)
    alerts = json.load(open(SITE / "alerts.json", encoding="utf-8")) if (SITE / "alerts.json").exists() else {}
    cyc_old = json.load(open(SITE / "cycle.json", encoding="utf-8")) if (SITE / "cycle.json").exists() else {}
    cyc = cycle.build(pill, frames, rates, units, alerts, cyc_old)
    scored = cyc.pop("_scored")
    print(f"[intel] cycle: {len(cyc['segments'])} segments ({time.time() - t0:.0f}s)")
    rb = rulebook.build(scored, rates, frames)
    print(f"[intel] rulebook: {rb['totals']} ({time.time() - t0:.0f}s)")
    rpl, rpl_lazy = replay.build(scored, rates, frames)
    print(f"[intel] replay: {rpl['summary']['turns']} ({time.time() - t0:.0f}s)")
    lib = library.build()
    # statements each publisher contributes to Broker Pulse (Fearnleys channels pooled)
    tone = units.desk.replace({"Fearnleys PDF": "Fearnleys", "Fearnleys Research": "Fearnleys"}).value_counts()
    for p in lib["publishers"]:
        p["tone"] = int(tone.get(p["name"], 0))
    ak = ask.build(cyc, pul, trk, units, lib, rb, rpl)
    tops = [q["id"] for q in ak["questions"] if q["category"] == "Buy or Sell?"][:4]
    pipe = pipeline_summary()
    tc = today.build(cyc, pul, frames, pipe, tops)

    # consensus extremes -> waves
    for seg, ex in trk.get("consensus_extremes", {}).items():
        if seg in pul["waves"]:
            pul["waves"][seg]["latest"]["oos_extremes"] = ex

    # benchmark rate aligned to the wave weeks (simulator / overlays)
    for seg, w in pul["waves"].items():
        if seg in rates:
            rt = rates[seg].dropna()
            wk = pd.to_datetime(w["weeks"])
            al = rt.reindex(rt.index.union(wk)).sort_index().ffill(limit=2).reindex(wk)
            w["rate"] = [None if pd.isna(v) else round(float(v), 2) for v in al.values]
            w["rate_label"] = RATE_LABEL.get(seg)
    # split waves into lazy per-segment files
    for seg, w in pul["waves"].items():
        write_json(f"pulse_waves/{seg}.json", {k: v for k, v in w.items() if k in LAZY_WAVE_KEYS or k == "label"})
        for k in list(w.keys()):
            if k in LAZY_WAVE_KEYS:
                del w[k]

    market_as_of = max(c["week"] for c in cyc["segments"].values())
    meta = {"schema": SCHEMA_VERSION, "built_utc": utc_now(), "market_as_of": market_as_of,
            "broker_week": pul["as_of_week"], "kb_through": lib.get("kb_through")}
    files = {
        "today_call.json": {**meta, **tc},
        "broker_pulse.json": {**meta, **pul},
        "cycle_score.json": {**meta, **cyc, "rate_labels": RATE_LABEL},
        "track_record.json": {**meta, **trk},
        "ask_playbook.json": {**meta, **ak},
        "library_digest.json": {**meta, **lib},
        "rulebook.json": {**meta, **rb},
        "replay.json": {**meta, **rpl},
    }
    for seg, obj in rpl_lazy.items():
        write_json(f"replay/{seg}.json", obj)
    for name, obj in files.items():
        write_json(name, obj)

    # manifest
    entries = {}
    for p in sorted(SITE.rglob("*.json")):
        rel = p.relative_to(SITE).as_posix()
        if not (rel in files or rel.startswith(("pulse_waves/", "library_pub/", "search/", "replay/"))):
            continue
        b = p.read_bytes()
        try:
            o = json.loads(b)
            recs = len(o.get("docs") or o.get("issues") or o.get("rules") or o.get("questions") or o.get("segments") or o.get("waves") or []) if isinstance(o, dict) else len(o)
        except Exception:
            recs = None
        entries[rel] = {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest(), "records": recs}
    write_json("manifest.json", {**meta, "files": entries}, compact=False)
    print(f"[intel] wrote {len(files)} views + {len(entries) - len(files)} lazy files in {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
