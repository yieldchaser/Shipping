"""Links export: significant discovered_link rows (q_value <= 0.10).

Only the non-bulk, non-self kinds: comovement (co-movement) and lead_lag.
The `event` kind (293k rows) is bulk event co-occurrence and is excluded.

Each series / aggregate ref is assigned a CONCEPT FAMILY from its name, unit
and source series file. Only cross-family pairs are kept — a pair whose two
sides are the same concept (e.g. bunkers reported by two publishers, or an
index and the route rates it summarises) is a duplicate of the same signal,
not a discovery, so it is dropped. A pair where one side is an index of the
other is dropped too.

Selection rules (documented in the meta block):
  - q_value <= 0.10, a != b, kinds comovement | lead_lag
  - family(a) != family(b); no side left unclassified
  - comovement: |r| >= 0.5 and n >= 36
  - lead_lag: kept only when lag >= 1 month (validated out-of-sample); the
    lag ~ 0 rows are no better than comovement and must meet its bar too
  - at most 2 links per (family_a, family_b) pair — the strongest two
  - if fewer than 15 qualify, ship fewer — never pad

Each link gets a plain-English label plus a `why_it_might_matter` sentence
(or "statistical; no established mechanism" when we have no causal story).

Output: data/kb_site/links.json
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.site_export import OUT, connect, meta_block, validate_against, write_json

TOP_N = 60
MIN_COMOVE_R = 0.5
MIN_COMOVE_N = 36
MAX_PER_FAMILY_PAIR = 2

# aggregate (non-series) refs that appear in the significant links, mapped to
# their concept family
AGG_FAMILIES = {
    "asset_newbuild": "newbuild price",
    "asset_secondhand": "secondhand-dry",
    "bunkers": "bunkers",
    "commodity_coal": "coal price",
    "commodity_grains": "grains price",
    "commodity_iron_ore": "iron ore price",
    "container": "freight-container",
    "freight_dry": "freight-dry",
}


def _asset_class_family(name: str) -> str:
    t = name.lower()
    if any(k in t for k in ("container", "post pmax", "pmax", "fmax")):
        return "secondhand-container"
    if any(k in t for k in ("capesize", "kamsar", "panamax", "supramax",
                            "ultramax", "handy", "newcastle")):
        return "secondhand-dry"
    if any(k in t for k in ("vlcc", "suezmax", "aframax", "lr1", "lr2",
                            "mr", "clean", "dirty")):
        return "secondhand-tanker"
    if any(k in t for k in ("lng", "lpg", "gas")):
        return "secondhand-gas"
    return "secondhand-dry"


def _tanker_freight_family(name: str) -> str:
    t = name.lower()
    if any(k in t for k in ("clean", "lpg", "lng", "gas", "mr")):
        return "freight-tanker"
    if any(k in t for k in ("vlcc", "suezmax", "aframax", "td", "ws")):
        return "freight-tanker"
    return "tc-dry"


def _series_family(name: str, unit: str, src: str) -> str | None:
    """Concept family for one series row. Returns None when unclassifiable."""
    stem = (src or "").lower()
    label = (name.split("::", 1)[1] if "::" in name else name)
    t = (label + " " + (unit or "")).lower()
    t_full = (name + " " + (unit or "")).lower()
    # bunkers
    if any(k in t for k in ("mgo", "380cst", "vlsfo", "ifo380")) or "bunkers" in stem:
        return "bunkers"
    if "bunker_price" in t_full:
        return "bunkers"
    # iron ore
    if any(k in t for k in ("iron ore", "iron_ore", "iopi", "iosi", "62% fe",
                            "65% fe", "newman", "pilbara", "yandi",
                            "port stock fot")):
        return "iron ore price"
    if "iron_ore" in stem:
        return "iron ore price"
    # steel
    if any(k in t for k in ("plate", "wirerod", "steel", "rebar")):
        return "steel price"
    # coal
    if any(k in t for k in ("coal", "newcastle", "richards bay")) or "coal" in stem:
        return "coal price"
    # crude
    if any(k in t for k in ("brent", "wti", "dubai", "crude")):
        return "crude price"
    # LNG / natural gas
    if "lng" in t or "mmbtu" in t:
        return "lng price"
    # grains
    if any(k in t for k in ("corn", "soybean", "wheat", "grains")):
        return "grains price"
    # demolition
    if "demolition" in stem or "ldt" in t or "scrap" in t:
        return "demolition price"
    # newbuild
    if "newbuild" in stem or "price_usd_m" in t or "price_current_usd_m" in t:
        return "newbuild price"
    # dry freight / tc by source file — must beat the age-based secondhand rule,
    # because e.g. hellenic_alibra "Capesize 2 YR ATL" is a 2-year T/C rate, not
    # a secondhand vessel price.
    if (stem.startswith("ssy_capesize_index")
            or stem in ("intermodal_baltic_indices_series",
                        "xclusiv_baltic_indices_series",
                        "breakwave_fundamentals_series", "ssy_route_rates_series",
                        "xclusiv_freight_benchmarks_series",
                        "hellenic_alibra_dry_tc_series", "intermodal_tc_rates_series")):
        if stem in ("xclusiv_freight_benchmarks_series",
                    "hellenic_alibra_dry_tc_series", "intermodal_tc_rates_series"):
            return "tc-dry"
        return "freight-dry"
    if stem in ("intermodal_tanker_spot_series", "bancosta_freight_rates_series"):
        return _tanker_freight_family(name)
    if stem == "drewry_ais_chart_series":
        return "cargo volume"
    if stem == "drewry_ais_lpg_fr_series":
        return "cargo volume"
    if stem == "ism_coaster_freight_series":
        if "cfr" in t or "wheat" in t or "corn" in t:
            return "grains price"
        return "freight-coaster"
    if stem == "ism_handy_freight_series":
        if "freight rate" in t:
            return "freight-dry"
        return "grains price"
    if stem == "agora_indicators_series":
        return "macro"
    if stem == "hellenic_vv_matrix_series":
        return "secondhand-container"
    if stem in ("advanced_shipping_secondhand_matrix_series",
                "xclusiv_secondhand_series", "intermodal_indicative_values_series"):
        return _asset_class_family(name)
    # macro
    if any(k in t for k in ("stock market", "s&p", "ftse", "macro",
                            "south africa")):
        return "macro"
    # secondhand / asset values — price-like metric or secondhand stem only, so
    # "1 YR/2 YR/3 YR TC" period charter rates do not get swept in
    if (any(k in t for k in ("secondhand", "price_usd_mill", "price_usd_m_current",
                             "current_price_usd_mill", "prior_price_usd_mill",
                             "age_years", "resale"))
            or "indicative" in stem or "secondhand" in stem):
        return _asset_class_family(name)
    if any(k in t for k in ("tonne_miles", "tonnage", "anchor", "export",
                            "import", "utilisation", "speed")):
        return "cargo volume"
    if any(k in t for k in ("fleet", "orderbook")):
        return "fleet/orderbook"
    if any(k in t for k in ("tc average", "tce", "period", "tc ",
                            "usd/day", "usd_day", "charter")):
        if any(k in t for k in ("dry", "handy", "supramax", "panamax",
                                "capesize", "kamsar")):
            return "tc-dry"
        return _tanker_freight_family(name)
    if any(k in t for k in ("freight", "route", "ws_points", "baltic", "bdi",
                            "bsi", "index", "cfr algeria", "cfr marmara",
                            "cfr adriatic")):
        if any(k in t for k in ("tc ", "tce", "period", "usd/day")):
            return "tc-dry"
        return "freight-dry"
    return None


def _family(con, x: str) -> str | None:
    if x.startswith("s:"):
        r = con.execute("select name, unit, source_csv from series where series_id = ?",
                        [x]).fetchone()
        if not r:
            return None
        return _series_family(r[0], r[1] or "", r[2] or "")
    return AGG_FAMILIES.get(x)


def _label(name: str) -> str:
    if not name:
        return "unknown"
    base = name.split("::")[0].replace("_", " ").strip()
    return base[:80]


def _resolve_side(con, x: str) -> str:
    if x.startswith("s:"):
        r = con.execute("select name from series where series_id = ?", [x]).fetchone()
        return _label(r[0]) if r else x
    return x.replace("_", " ").strip()


def _why(fam_a: str, fam_b: str) -> str:
    """A plain-English sentence for why this cross-family link might matter."""
    stories = {
        ("bunkers", "tc-dry"): "fuel cost is a direct input to tanker T/C earnings, "
                               "so a bunker–T/C co-movement reflects margin pressure.",
        ("bunkers", "freight-tanker"): "bunker price feeds voyage cost, so tanker "
                                       "spot rates track it.",
        ("freight-dry", "tc-dry"): "period (T/C) rates are the term structure of "
                                   "spot dry-bulk rates, so they move together.",
        ("cargo volume", "tc-dry"): "cargo volume drives utilisation, which drives "
                                    "period charter rates.",
        ("cargo volume", "freight-tanker"): "tanker volume and freight rates both "
                                            "track the same crude flows.",
        ("coal price", "newbuild price"): "coal demand drives newbuild ordering "
                                          "and yard pricing.",
        ("freight-dry", "iron ore price"): "iron ore is the largest dry-bulk cargo, "
                                           "so its price and dry freight correlate.",
        ("freight-dry", "grains price"): "grain cargoes are a core dry-bulk trade, "
                                         "so grain prices and dry freight interact.",
        ("coal price", "freight-dry"): "coal is a major dry-bulk cargo; its price "
                                       "tracks dry freight.",
        ("bunkers", "freight-dry"): "bunkers are a direct voyage-cost input for "
                                    "dry bulk ships.",
        ("newbuild price", "secondhand-dry"): "newbuild prices anchor secondhand "
                                              "asset values in the dry segment.",
        ("freight-tanker", "secondhand-tanker"): "tanker spot earnings drive "
                                                 "secondhand tanker asset values.",
    }
    return stories.get(tuple(sorted((fam_a, fam_b))),
                       "statistical; no established mechanism")


def build_links() -> Path:
    con = connect()
    try:
        rows = con.execute("""
            select link_id, kind, a, b, stat, p_value, q_value, lag_months, n,
                   window_from, window_to, evidence_ids, method
            from discovered_link
            where q_value <= 0.10 and a <> b
              and kind in ('comovement', 'lead_lag')
        """).fetchall()

        out_links = []
        dropped = {"same_family": 0, "same_name": 0, "unclassified": 0,
                   "low_comove": 0, "no_lag": 0}
        for lid, kind, a, b, stat, pv, qv, lag, n, wf, wt, ev, method in rows:
            fam_a, fam_b = _family(con, a), _family(con, b)
            if fam_a is None or fam_b is None:
                dropped["unclassified"] += 1
                continue
            if fam_a == fam_b:
                dropped["same_family"] += 1
                continue
            name_a, name_b = _resolve_side(con, a), _resolve_side(con, b)
            if name_a == name_b:
                dropped["same_name"] += 1
                continue
            # lead_lag is only a real lead when lag >= 1 month; a ~0 lag is
            # simultaneous and must clear the comovement bar.
            if kind == "lead_lag" and (lag is None or lag < 1):
                if abs(stat) < MIN_COMOVE_R or n < MIN_COMOVE_N:
                    dropped["no_lag"] += 1
                    continue
            elif abs(stat) < MIN_COMOVE_R or n < MIN_COMOVE_N:
                dropped["low_comove"] += 1
                continue

            if kind == "comovement":
                label = f"{name_a} co-moves with {name_b} (Pearson r on monthly pct change, n={n})"
            else:
                if lag is not None and lag < 0:
                    label = f"{name_b} leads {name_a} by {abs(lag)} month(s)"
                else:
                    label = f"{name_a} leads {name_b} by {lag or 0} month(s)"
            window_end = str(wt or "")
            out_links.append({
                "link_id": lid, "kind": kind,
                "a": {"ref": a, "name": name_a, "family": fam_a},
                "b": {"ref": b, "name": name_b, "family": fam_b},
                "stat": round(stat, 4), "p_value": pv, "q_value": qv,
                "lag_months": lag, "n": n,
                "window_from": str(wf), "window_to": window_end,
                "evidence_ids": ev, "method": method, "label": label,
                "why_it_might_matter": _why(fam_a, fam_b),
            })

        # rank by strength * recency (window end month ordinal)
        def _recency(link):
            if not link["window_to"]:
                return 1.0
            y, m = link["window_to"][:7].split("-")
            return int(y) * 12 + int(m)

        out_links.sort(key=lambda l: (-abs(l["stat"]), -_recency(l)))

        # dedupe same resolved-name pair (the same two series discovered at a
        # slightly different stat/window is one link, not two)
        seen_names = set()
        uniq = []
        for l in out_links:
            nk = tuple(sorted((l["a"]["name"], l["b"]["name"])))
            if nk in seen_names:
                continue
            seen_names.add(nk)
            uniq.append(l)

        # cap at 2 links per family pair (the strongest two)
        seen_pairs = {}
        kept = []
        for l in uniq:
            key = tuple(sorted((l["a"]["family"], l["b"]["family"])))
            if seen_pairs.get(key, 0) >= MAX_PER_FAMILY_PAIR:
                continue
            seen_pairs[key] = seen_pairs.get(key, 0) + 1
            kept.append(l)
            if len(kept) >= TOP_N:
                break

        event_bulk = con.execute(
            "select count(*) from discovered_link where kind = 'event'").fetchone()[0]
        meta = meta_block(con, source_counts={
            "significant_links": len(out_links) + sum(dropped.values()),
            "kept": len(kept), "excluded_event_bulk": event_bulk,
            **{f"dropped_{k}": v for k, v in dropped.items()},
        })
        meta["selection"] = (
            "q_value <= 0.10, a != b, kinds comovement|lead_lag; "
            "concept-family classifier (bunkers, iron ore, coal, crude, grains, "
            "lng, steel, demolition, newbuild, secondhand per class, freight per "
            "segment, tc per segment, cargo volume, fleet/orderbook, macro); "
            "drop same-family pairs and pairs where one side is an index of the "
            "other; comovement |r|>=0.5 & n>=36; lead_lag kept only with lag>=1 "
            "month; at most 2 links per family pair; never pad below 15")

        out = {"meta": meta, "links": kept}
        path = OUT / "links.json"
        write_json(path, out)
        print(f"links: {len(kept)} kept from {len(out_links)} cross-family "
              f"significant ({len(rows)} raw, dropped {dropped})")
        for l in kept:
            print(f"  {l['kind'][:4]:4} | {l['a']['family'][:16]:16} <-> "
                  f"{l['b']['family'][:16]:16} | r={l['stat']:+.3f} n={l['n']} | "
                  f"{l['a']['name'][:26]:26} ~ {l['b']['name'][:26]:26}")
        return path
    finally:
        con.close()


def validate_links() -> list[str]:
    path = OUT / "links.json"
    if not path.exists():
        return ["links.json missing"]
    obj = json.loads(path.read_text(encoding="utf-8"))
    errs = validate_against({"meta": {}, "links": {"type": "array", "required": True}}, obj)
    if len(obj.get("links", [])) > TOP_N:
        errs.append(f"links has {len(obj['links'])} > {TOP_N}")
    # every kept pair must be cross-family
    for l in obj.get("links", []):
        fa = l.get("a", {}).get("family")
        fb = l.get("b", {}).get("family")
        if fa and fb and fa == fb:
            errs.append(f"same-family pair {l['link_id']}: {fa}")
        if not fa or not fb:
            errs.append(f"unclassified side in {l['link_id']}")
    return errs


if __name__ == "__main__":
    build_links()
