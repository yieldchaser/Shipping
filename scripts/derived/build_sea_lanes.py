#!/usr/bin/env python3
"""Build the sea-lane network used by the Tracking tab's Distance & Routing view.

Writes assets/tracking/sea_lanes.js: open-water waypoints (hand placed, below) plus every lane
between two waypoints whose great-circle track stays clear of land, tested against Natural Earth
50m coastlines with a ~2 NM buffer. Narrow passages the 50m coastline cannot resolve (canals,
Bosporus/Dardanelles, Oresund, Sunda, Tsugaru) are fixed links listed in FORCED.

assets/tracking/sea_routes.js runs the shortest-path search over this network in the browser.

Needs the Natural Earth 50m coastline shapefile (the copy Cartopy caches is used by default):
    python scripts/derived/build_sea_lanes.py [--coastline PATH/ne_50m_coastline.shp]
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pyogrio
import shapely
from shapely.ops import polygonize, unary_union

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "assets" / "tracking" / "sea_lanes.js"
PORTS = REPO / "data" / "views" / "signal" / "routing_ports.json"
DEFAULT_COAST = Path.home() / ".local/share/cartopy/shapefiles/natural_earth/physical/ne_50m_coastline.shp"
R_NM = 3440.065
MAX_LANE_NM = 6000      # longest single lane tried
BUFFER_DEG = 0.03       # ~2 NM clearance from land
SAMPLES_PER_100NM = 4   # points sampled along each lane

# id, lat, lon  (all in open water; the build fails if one is on land)
NODES = [
    # North-west Europe, Baltic, North Atlantic
    ("NSEA_S", 52.4, 3.2), ("NSEA_N", 57.0, 4.5), ("DOVER", 51.0, 1.6), ("CHANNEL_W", 49.6, -5.2),
    ("SKAGEN", 57.95, 10.9), ("KATTEGAT", 56.6, 11.6), ("ORESUND_N", 56.1, 12.55), ("ORESUND_S", 55.4, 12.85),
    ("BALTIC_S", 55.0, 14.0), ("BORNHOLM_E", 55.3, 15.6), ("BALTIC_C", 57.0, 19.3), ("GOTLAND_N", 58.6, 20.3),
    ("GULF_FIN_W", 59.6, 23.0), ("GULF_FIN", 60.0, 26.5), ("FAIR_ISLE", 59.75, -1.1), ("SCOTLAND_N", 59.2, -6.5),
    ("IRELAND_W", 53.5, -11.5), ("IRISH_S", 51.5, -6.5), ("BISCAY", 45.5, -8.5), ("FINISTERRE", 43.4, -10.0),
    ("PORTUGAL", 38.5, -10.0), ("ST_VINCENT", 36.7, -9.3), ("CANARY", 28.6, -16.0), ("CANARY_W", 28.0, -19.0),
    ("CAP_BLANC", 21.0, -18.0), ("AZORES", 38.0, -30.0), ("SABLE", 43.0, -60.0), ("NEWFOUNDLAND", 46.0, -50.0),
    ("ST_LAWRENCE", 48.5, -62.0), ("NY_OFF", 40.2, -73.3), ("HATTERAS", 35.0, -74.6), ("BAHAMAS_N", 28.5, -76.0),
    # Mediterranean, Black Sea
    ("GIB", 35.95, -5.6), ("ALBORAN", 36.1, -2.5), ("MED_W", 37.8, 4.5), ("LION", 42.3, 5.0),
    ("LIGURIAN", 43.6, 8.8), ("CORSICA_E", 42.4, 10.0), ("SARDINIA_S", 38.4, 8.8), ("TYRRHENIAN", 39.8, 12.0),
    ("SICILY_CH", 37.3, 11.6), ("MALTA", 36.2, 14.0), ("MESSINA", 38.2, 15.63), ("IONIAN", 37.0, 18.0),
    ("OTRANTO", 40.2, 18.9), ("ADRIATIC_C", 42.5, 16.0), ("ADRIATIC_N", 44.6, 13.0), ("KYTHERA", 35.95, 23.3),
    ("MED_C", 34.8, 19.5), ("CRETE_S", 34.4, 25.0), ("AEGEAN", 37.6, 24.6), ("AEGEAN_N", 39.75, 25.7),
    ("DARD_S", 40.03, 26.17), ("DARD_N", 40.42, 26.72), ("MARMARA", 40.75, 28.2), ("BOS_S", 41.0, 28.99),
    ("BOS_N", 41.25, 29.13), ("BLACK_W", 43.4, 30.0), ("BLACK_NW", 45.6, 30.8), ("BLACK_C", 43.2, 34.0),
    ("BLACK_E", 44.3, 37.3), ("RHODES_STR", 35.95, 27.5), ("LEVANT", 33.5, 33.5), ("PORT_SAID", 31.45, 32.35),
    # Red Sea, Arabian Sea, Gulf
    ("SUEZ_S", 29.85, 32.55), ("RED_N", 27.0, 34.6), ("RED_C", 20.0, 38.8), ("RED_S", 15.0, 41.8),
    ("BAB", 12.6, 43.35), ("ADEN_W", 12.4, 45.5), ("ADEN_E", 13.0, 51.0), ("ARABIAN", 14.2, 57.5),
    ("RAS_ALHADD", 22.8, 60.4), ("OMAN_GULF", 25.0, 57.6), ("HORMUZ", 26.55, 56.45), ("GULF_E", 26.0, 55.0),
    ("GULF_C", 26.9, 52.5), ("GULF_N", 28.8, 49.9), ("SOMALIA_E", 2.0, 52.0),
    # Indian Ocean, Bay of Bengal
    ("INDIA_W", 15.0, 72.0), ("COMORIN", 7.0, 76.5), ("DONDRA", 5.5, 80.6), ("SL_E", 7.0, 82.3),
    ("INDIA_E", 13.5, 81.6), ("BENGAL_N", 20.3, 88.3), ("BENGAL_C", 13.0, 88.0), ("ANDAMAN_S", 9.8, 93.6),
    ("SIX_DEG", 6.2, 94.3), ("INDIAN_SW", -30.0, 60.0), ("INDIAN_C", -10.0, 75.0), ("MOZ_CH", -17.0, 41.5),
    ("MADAGASCAR_N", -10.5, 50.0), ("AFR_SE", -30.5, 32.2), ("SA_SE", -34.6, 27.0), ("CAPE", -35.6, 20.6),
    ("CAPE_W", -35.0, 17.6),
    # Malacca, Indonesia, South China Sea, East Asia
    ("MALACCA_W", 6.2, 95.2), ("MALACCA_1", 5.2, 98.0), ("MALACCA_2", 3.4, 100.4), ("MALACCA_3", 2.2, 101.8),
    ("SINGAPORE", 1.15, 103.6), ("SG_E", 1.35, 104.5), ("SUMATRA_W", -1.0, 96.8), ("SUMATRA_SW", -5.5, 101.5),
    ("SUNDA_S", -6.5, 104.9), ("SUNDA_M", -5.95, 105.85), ("SUNDA_N", -5.6, 106.3), ("JAVA_SEA", -5.3, 110.0),
    ("KARIMATA", -1.8, 108.7), ("NATUNA_W", 3.0, 106.0), ("LOMBOK", -8.6, 115.75), ("LOMBOK_N", -7.5, 116.2),
    ("MAKASSAR_S", -4.0, 118.0), ("MAKASSAR_N", 1.5, 119.2), ("CELEBES", 4.5, 123.0), ("SANGIHE", 5.0, 126.2),
    ("SIBUTU", 4.7, 119.4), ("SULU", 8.0, 120.0), ("MINDORO", 12.3, 120.0), ("PHIL_E", 12.0, 128.5),
    ("VIETNAM_S", 7.5, 107.0), ("SCS", 13.0, 113.0), ("SCS_NE", 16.5, 118.0), ("HK_OFF", 21.6, 114.6),
    ("LUZON", 20.6, 121.3), ("TAIWAN_STR", 24.3, 119.7), ("TAIWAN_E", 23.5, 123.0), ("ECS", 30.6, 123.4),
    ("YELLOW", 35.4, 123.0), ("BOHAI_ENT", 38.3, 121.6), ("BOHAI", 38.8, 119.4), ("KOREA_SW", 33.75, 125.6),
    ("KOREA_STR", 34.4, 129.0), ("KYUSHU_W", 32.5, 128.8), ("KYUSHU_S", 30.0, 131.5), ("JAPAN_S", 32.8, 135.0),
    ("JAPAN_SE", 34.4, 139.9), ("HONSHU_E", 37.5, 142.0), ("JAPAN_SEA", 38.5, 134.0), ("TSUGARU_W", 41.5, 139.9),
    ("TSUGARU_E", 41.5, 141.7), ("RYUKYU_E", 27.0, 130.5),
    # Australia, Pacific islands
    ("TIMOR", -11.0, 125.0), ("ARAFURA", -9.5, 133.0), ("TORRES", -10.4, 141.6), ("AUS_NW", -18.8, 116.5),
    ("NW_CAPE", -21.3, 113.3), ("AUS_W", -26.0, 111.5), ("AUS_SW", -35.6, 114.6), ("AUS_S", -38.5, 135.0),
    ("BASS", -39.3, 146.5), ("GABO", -37.9, 150.6), ("AUS_SE", -33.5, 152.6), ("SMOKY", -30.9, 153.6),
    ("BYRON", -28.5, 154.1), ("FRASER", -25.0, 153.8), ("AUS_E", -22.0, 153.5), ("CORAL_N", -10.5, 157.5),
    ("JOMARD", -11.3, 152.3), ("SOLOMON_SEA", -7.5, 153.0), ("NI_E", -5.0, 153.9), ("PAC_W", 0.0, 155.0),
    ("TASMAN", -38.0, 160.0),
    # Americas
    ("FL_E", 27.5, -79.8), ("FL_MIAMI", 25.5, -79.8), ("FL_KEYS", 24.2, -81.0), ("FL_STR", 24.3, -82.5),
    ("GULF_MEX", 26.5, -90.5), ("YUCATAN", 21.8, -85.9), ("CARIB_W", 16.0, -81.5), ("CARIB", 15.0, -72.0),
    ("WINDWARD", 19.9, -73.8), ("MONA", 18.3, -67.8), ("ANEGADA", 18.9, -64.0), ("ANTILLES_E", 16.0, -58.5),
    ("TRINIDAD", 11.6, -60.0), ("PANAMA_A", 9.4, -79.92), ("PANAMA_P", 8.85, -79.52), ("GULF_PAN", 7.2, -79.3),
    ("PAC_PAN", 6.5, -82.0), ("COCOS", 8.0, -88.0), ("ECUADOR", -2.0, -82.0), ("PERU", -12.0, -79.0),
    ("CHILE", -33.0, -73.0), ("CHILE_S", -50.0, -77.5), ("HORN", -57.2, -66.5), ("PATAGONIA", -47.0, -62.0),
    ("PLATE", -36.0, -54.0), ("BRAZIL_S", -25.5, -45.5), ("CABO_FRIO", -23.5, -41.5), ("BRAZIL_E", -20.5, -39.6),
    ("ABROLHOS", -18.0, -37.8), ("BAHIA", -13.5, -37.8), ("RECIFE", -8.5, -34.3), ("BRAZIL_NE", -5.0, -34.5),
    ("AMAZON", 2.0, -46.0), ("MEXICO_W", 14.0, -100.0), ("BAJA", 22.0, -111.0), ("BAJA_W", 28.0, -116.5),
    ("CAL", 33.4, -119.5), ("MENDOCINO", 40.5, -125.5), ("PUGET", 48.4, -125.2), ("ALEUT_S", 48.0, -170.0),
    # West Africa, open South Atlantic
    ("DAKAR", 14.7, -18.6), ("SIERRA", 8.0, -15.0), ("LIBERIA", 4.0, -11.0), ("GUINEA", 2.0, 4.0),
    ("ANGOLA", -15.0, 10.0), ("ST_HELENA", -16.0, -6.0), ("ASCENSION", -8.0, -14.5), ("TRISTAN", -37.0, -12.0),
    # Open Pacific
    ("HAWAII_N", 23.0, -158.0), ("PAC_C", 30.0, 175.0),
]

# Fixed links through passages too narrow for the 50m coastline. Tag marks canals/capes.
FORCED = [
    ("PORT_SAID", "SUEZ_S", "suez"), ("SUEZ_S", "RED_N", None), ("PANAMA_A", "PANAMA_P", "panama"),
    ("KATTEGAT", "ORESUND_N", None), ("ORESUND_N", "ORESUND_S", None), ("ORESUND_S", "BALTIC_S", None),
    ("AEGEAN_N", "DARD_S", None), ("DARD_S", "DARD_N", None), ("DARD_N", "MARMARA", None),
    ("MARMARA", "BOS_S", None), ("BOS_S", "BOS_N", None), ("BOS_N", "BLACK_W", None),
    ("SUNDA_S", "SUNDA_M", None), ("SUNDA_M", "SUNDA_N", None), ("TSUGARU_W", "TSUGARU_E", None),
    ("MESSINA", "TYRRHENIAN", None), ("MESSINA", "IONIAN", None),
    ("SINGAPORE", "SG_E", None), ("MALACCA_3", "SINGAPORE", None),
]
# Lanes found automatically get a cape tag from their track, so a canal choice can ban them:
# rounding Africa = crossing 20E south of 30S; rounding South America = crossing 67W south of 50S.
CAPE_MERIDIANS = (("cape", 20.0, -30.0), ("horn", -67.0, -50.0))


def cape_tag(pts):
    for tag, lon0, lat_max in CAPE_MERIDIANS:
        lon, lat = pts[:, 0], pts[:, 1]
        side = np.sign(lon - lon0)
        cross = np.nonzero((side[:-1] * side[1:] < 0) & (np.abs(lon[:-1] - lon[1:]) < 180))[0]
        if any(min(lat[i], lat[i + 1]) < lat_max for i in cross):
            return tag
    return None


def gc_points(a, b, n):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    d = 2 * math.asin(math.sqrt(math.sin((la2 - la1) / 2) ** 2 +
                                math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))
    if d == 0:
        return np.array([[a[1], a[0]]]), 0.0
    f = np.linspace(0, 1, n)
    A = np.sin((1 - f) * d) / math.sin(d)
    B = np.sin(f * d) / math.sin(d)
    x = A * math.cos(la1) * math.cos(lo1) + B * math.cos(la2) * math.cos(lo2)
    y = A * math.cos(la1) * math.sin(lo1) + B * math.cos(la2) * math.sin(lo2)
    z = A * math.sin(la1) + B * math.sin(la2)
    return np.column_stack([np.degrees(np.arctan2(y, x)), np.degrees(np.arctan2(z, np.hypot(x, y)))]), d * R_NM


def land_polygons(coast):
    """Coastline rings -> land polygons. Rings cut by the antimeridian (Afro-Eurasia at Chukotka)
    are closed over the nearest pole; that also makes the Arctic 'land', which routing never uses."""
    merged = shapely.line_merge(unary_union(list(coast)))
    lines = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
    closed = []
    for ln in lines:
        c = list(ln.coords)
        if c[0] != c[-1] and abs(c[0][0]) > 179.9 and abs(c[-1][0]) > 179.9:
            pole = 90.0 if (c[0][1] + c[-1][1]) > 0 else -90.0
            c = c + [(c[-1][0], pole), (c[0][0], pole), c[0]]
        closed.append(shapely.LineString(c))
    polys = list(polygonize(unary_union(closed)))
    land = unary_union(polys)
    for name, lon, lat in (("Arabia", 45, 24), ("France", 2, 47), ("China", 105, 35), ("Africa", 20, 5),
                           ("Brazil", -50, -10), ("USA", -100, 40), ("Australia", 135, -25)):
        if not land.contains(shapely.Point(lon, lat)):
            raise SystemExit(f"land polygons incomplete: {name} not land")
    return land


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coastline", default=str(DEFAULT_COAST))
    args = ap.parse_args()

    coast = pyogrio.read_dataframe(args.coastline).geometry.values
    land = land_polygons(coast)
    land_buf = land.buffer(BUFFER_DEG)
    shapely.prepare(land_buf)
    shapely.prepare(land)

    pos = {n[0]: (n[1], n[2]) for n in NODES}
    assert len(pos) == len(NODES), "duplicate node id"
    wet = [k for k, (la, lo) in pos.items() if shapely.intersects_xy(land, lo, la)]
    if wet:
        raise SystemExit(f"nodes on land: {wet}")

    forced = {tuple(sorted(e[:2])): e[2] for e in FORCED}
    ids = list(pos)
    lanes = []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            key = tuple(sorted((a, b)))
            pts, nm = gc_points(pos[a], pos[b], 2)
            if key in forced:
                lanes.append((a, b, round(nm, 1), forced[key]))
                continue
            if nm > MAX_LANE_NM:
                continue
            n = max(8, int(nm / 100 * SAMPLES_PER_100NM))
            pts, nm = gc_points(pos[a], pos[b], n)
            # Plain land anywhere on the track; the ~2 NM buffer away from the two ends (waypoints in
            # narrow water such as Port Said or the Gulf of Suez sit inside the buffer themselves)
            if shapely.intersects_xy(land, pts[:, 0], pts[:, 1]).any():
                continue
            ends = np.minimum(np.hypot(pts[:, 0] - pos[a][1], pts[:, 1] - pos[a][0]),
                              np.hypot(pts[:, 0] - pos[b][1], pts[:, 1] - pos[b][0])) < 0.2
            if shapely.intersects_xy(land_buf, pts[~ends, 0], pts[~ends, 1]).any():
                continue
            tag = cape_tag(pts)
            lanes.append((a, b, round(nm, 1), tag))

    # Every node must be reachable
    adj = {k: set() for k in ids}
    for a, b, _, _ in lanes:
        adj[a].add(b); adj[b].add(a)
    seen, stack = {ids[0]}, [ids[0]]
    while stack:
        for v in adj[stack.pop()]:
            if v not in seen:
                seen.add(v); stack.append(v)
    cut_off = sorted(set(ids) - seen)
    if cut_off:
        raise SystemExit(f"unreachable nodes: {cut_off}")

    # Port attachments: for every routing port, up to 3 of its 12 nearest waypoints reachable in a
    # straight line clear of land (the first ~8 NM from the port is not tested: ports sit on the coast).
    node_ll = np.array([[pos[k][0], pos[k][1]] for k in ids])
    ports = json.loads(PORTS.read_text(encoding="utf-8"))["ports"]
    attach, unchecked = {}, 0
    for row in ports:
        pid, la, lo = row[0], row[3], row[4]
        if la is None or lo is None:
            continue
        d = np.hypot(node_ll[:, 0] - la, (node_ll[:, 1] - lo) * math.cos(math.radians(la)))
        picks = []
        for j in np.argsort(d)[:12]:
            pts, nm = gc_points((la, lo), tuple(node_ll[j]), max(8, int(gc_points((la, lo), tuple(node_ll[j]), 2)[1] / 25)))
            near = np.hypot(pts[:, 1] - la, (pts[:, 0] - lo) * math.cos(math.radians(la))) < 0.13
            if not shapely.intersects_xy(land, pts[~near, 0], pts[~near, 1]).any():
                picks.append(int(j))
                if len(picks) == 3:
                    break
        if not picks:   # boxed in by the 50m coastline (rivers, lagoons): nearest two, unchecked
            picks = [int(j) for j in np.argsort(d)[:2]]
            unchecked += 1
        attach[str(pid)] = picks

    OUT.write_text(
        "/* GENERATED by scripts/derived/build_sea_lanes.py -- do not edit; edit the script and rebuild.\n"
        f" * {len(NODES)} open-water waypoints, {len(lanes)} lanes clear of land (Natural Earth 50m, ~2 NM buffer). */\n"
        "window.SEA_LANES = " + json.dumps({"nodes": [list(n) for n in NODES],
                                            "lanes": [list(l) for l in lanes],
                                            "ports": attach}, separators=(",", ":")) + ";\n",
        encoding="utf-8", newline="\n")
    print(f"{len(NODES)} nodes, {len(lanes)} lanes, {len(attach)} ports attached "
          f"({unchecked} by nearest waypoint only) -> {OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
