#!/usr/bin/env python3
"""Fleet Pulse: Drewry-style fleet indicators built from our own daily Signal Ocean positions.

Drewry's free weekly AIS reports (utilisation, laden/ballast speed, tonnage at anchor East/West)
stopped after week 45 of 2026. This rebuilds the same kind of indicators, per vessel class, from
data/geospatial/history/ais_positions_*.parquet (one row per ship per AIS fix, written daily by
scripts/acquire/signal_ocean_sync.py).

Per class and day (days with a full fleet snapshot only):
  ships         ships with a position that day
  laden_pct     share of ships laden (Signal's operational status): the closest free proxy for
                Drewry's "utilisation"; not the same method, so the two series are not spliced
  laden_kn      mean speed of laden ships at sea (> 5 kn)
  ballast_kn    mean speed of ballast ships at sea (> 5 kn)
  idle_pct      share of ships stopped (< 1 kn): at anchor, in port or waiting
  idle_east_pct / idle_west_pct
                stopped ships in the East (Indian Ocean, Pacific) / West (Atlantic, Med) as a
                share of all ships in the class; West = longitude -100 to 40

Outputs data/derived/fleet_pulse_daily.csv and data/views/signal/fleet_pulse.json (site).
Classes come from data/reference/benchmark_core_fleet.json, then the Signal registries (same
labels: LR2/LR1 = Aframax/Panamax tankers trading clean, MR2/MR1 clean).
"""
from __future__ import annotations

import csv
import json
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

REPO = Path(__file__).resolve().parents[2]
GEO = REPO / "data" / "geospatial"
HIST = GEO / "history"
PANEL = REPO / "data" / "reference" / "benchmark_core_fleet.json"
OUT_CSV = REPO / "data" / "derived" / "fleet_pulse_daily.csv"
OUT_JSON = REPO / "data" / "views" / "signal" / "fleet_pulse.json"

MIN_SNAPSHOT = 1500     # rows in a day for it to count as a full daily fleet snapshot
MIN_SHIPS = 60          # per class per day, below this the day is left out for that class
PANEL_CHANGES = ["2026-12-08"]   # dates the tracked ship list was rebuilt (class means can step)

SECTOR_OF = {
    "VLOC": "Dry bulk", "Capesize": "Dry bulk", "Post Panamax": "Dry bulk", "Panamax": "Dry bulk",
    "Supramax": "Dry bulk", "Handymax": "Dry bulk", "Handysize": "Dry bulk",
    "VLCC": "Crude tankers", "Suezmax": "Crude tankers", "Aframax": "Crude tankers",
    "LR2": "Product tankers", "LR1": "Product tankers", "MR2": "Product tankers", "MR1": "Product tankers",
    "LNG": "Gas", "VLGC": "Gas", "Midsize/LGC": "Gas", "Handy": "Gas",
}
ORDER = list(SECTOR_OF)


def class_map() -> dict[int, str]:
    cmap: dict[int, str] = {}
    for f, kind in (("signal_vessels_dry_bulk.json", "dry"), ("signal_vessels_tankers.json", "tank"),
                    ("signal_vessels_lng.json", "lng"), ("signal_vessels_lpg.json", "lpg")):
        p = GEO / f
        if not p.exists():
            continue
        for v in json.loads(p.read_text(encoding="utf-8")):
            c, sub = v.get("vesselClass"), v.get("currentVesselSubTypeID")
            if kind == "tank":
                c = {("Aframax", 2): "LR2", ("Panamax", 2): "LR1", ("Panamax", 1): None,
                     ("MR2", 1): None, ("MR1", 1): None}.get((c, sub), c)
            elif kind == "lng":
                c = "LNG"
            if c in SECTOR_OF and v.get("imo"):
                cmap[v["imo"]] = c
    if PANEL.exists():
        for s in json.loads(PANEL.read_text(encoding="utf-8")).get("sectors", {}).values():
            for v in s:
                if v.get("class") in SECTOR_OF:
                    cmap[v["imo"]] = v["class"]
    return cmap


def build() -> dict:
    con = duckdb.connect()
    cm = class_map()
    con.execute("create table cls(imo integer, vclass varchar)")
    con.executemany("insert into cls values (?, ?)", list(cm.items()))
    con.execute(f"""
        create table pos as
        select * from (
          select imo, cast(cast(datetime_utc as timestamp) as date) d, lat, lon, speed, is_laden,
                 row_number() over (partition by imo, cast(cast(datetime_utc as timestamp) as date)
                                    order by cast(datetime_utc as timestamp) desc) rn
          from read_parquet('{HIST.as_posix()}/ais_positions_*.parquet', union_by_name=true)
          where lat is not null and lon is not null) where rn = 1""")
    rows = con.execute(f"""
        with full_days as (select d from pos group by d having count(*) >= {MIN_SNAPSHOT})
        select vclass, d, count(*) ships,
               100.0 * avg(is_laden) laden_pct,
               avg(case when is_laden = 1 and speed > 5 then speed end) laden_kn,
               avg(case when is_laden = 0 and speed > 5 then speed end) ballast_kn,
               100.0 * avg(case when speed < 1 then 1 else 0 end) idle_pct,
               100.0 * avg(case when speed < 1 and not (lon >= -100 and lon < 40) then 1 else 0 end) idle_east_pct,
               100.0 * avg(case when speed < 1 and lon >= -100 and lon < 40 then 1 else 0 end) idle_west_pct
        from pos join cls using (imo)
        where d in (select d from full_days)
        group by 1, 2 having count(*) >= {MIN_SHIPS}
        order by 1, 2""").fetchall()
    cols = ["ships", "laden_pct", "laden_kn", "ballast_kn", "idle_pct", "idle_east_pct", "idle_west_pct"]
    series: dict[str, list] = {}
    for vclass, d, *vals in rows:
        series.setdefault(vclass, []).append(
            [d.isoformat()] + [vals[0]] + [None if x is None else round(float(x), 2) for x in vals[1:]])

    # 4-week change on MATCHED ships only (ships read on both days), so a change in which ships we
    # track (e.g. the list rebuilt on a panel_changes date) does not show up as a market move.
    days_all = sorted({p[0] for v in series.values() for p in v})

    def matched_chg(vclass: str, last_day: str) -> dict:
        tgt = date.fromordinal(date.fromisoformat(last_day).toordinal() - 28).isoformat()
        prev = [d for d in days_all if d <= tgt]
        if not prev:
            return {}
        r = con.execute(f"""
            with a as (select p.* from pos p join cls using (imo) where vclass = ? and d = ?),
                 b as (select p.* from pos p join cls using (imo) where vclass = ? and d = ?),
                 m as (select imo from a intersect select imo from b)
            select x, count(*),
                   100.0 * avg(is_laden),
                   avg(case when is_laden = 1 and speed > 5 then speed end),
                   avg(case when is_laden = 0 and speed > 5 then speed end),
                   100.0 * avg(case when speed < 1 then 1 else 0 end),
                   100.0 * avg(case when speed < 1 and not (lon >= -100 and lon < 40) then 1 else 0 end),
                   100.0 * avg(case when speed < 1 and lon >= -100 and lon < 40 then 1 else 0 end)
            from (select 'a' x, * from a union all select 'b' x, * from b) where imo in (select imo from m)
            group by x""", [vclass, last_day, vclass, prev[-1]]).fetchall()
        got = {row[0]: row[1:] for row in r}
        if "a" not in got or "b" not in got or got["a"][0] < MIN_SHIPS:
            return {}
        out = {"vs": prev[-1], "matched_ships": got["a"][0]}
        for i, k in enumerate(cols[1:], start=1):
            a, b = got["a"][i], got["b"][i]
            out[k] = None if a is None or b is None else round(float(a) - float(b), 2)
        return out

    classes = {}
    for c in sorted(series, key=ORDER.index):
        pts = series[c]
        latest = dict(zip(["date"] + cols, pts[-1]))
        classes[c] = {"sector": SECTOR_OF[c], "latest": latest,
                      "chg_4w": matched_chg(c, pts[-1][0]),
                      "first": pts[0][0], "days": len(pts), "daily": pts}
    all_days = sorted({p[0] for v in series.values() for p in v})
    return {"header": {
        "series_id": "fleet_pulse", "source": "Signal Ocean daily AIS positions (our tracked panel)",
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "as_of": all_days[-1] if all_days else None, "first_day": all_days[0] if all_days else None,
        "days": len(all_days), "panel_changes": PANEL_CHANGES,
        "columns": ["date"] + cols,
        "method": "Per class and day: laden share, mean laden/ballast speed at sea (>5 kn), share stopped "
                  "(<1 kn), split East/West (West = longitude -100 to 40). Laden share is a proxy for "
                  "Drewry utilisation, not the same method."},
        "classes": classes}


def main() -> int:
    out = build()
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8", newline="\n")
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["class", "sector"] + out["header"]["columns"])
        for c, v in out["classes"].items():
            for p in v["daily"]:
                w.writerow([c, v["sector"]] + p)
    h = out["header"]
    print(f"fleet pulse: {len(out['classes'])} classes, {h['days']} days {h['first_day']} -> {h['as_of']}")
    for c, v in out["classes"].items():
        L = v["latest"]
        print(f"  {c:12s} {L['ships']:4d} ships  laden {L['laden_pct']}%  idle {L['idle_pct']}%  "
              f"laden {L['laden_kn']} kn  ballast {L['ballast_kn']} kn  ({v['days']} days from {v['first']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
