"""W7 step 1 — deterministic fact store for the Desk Questions builder.

Reads every input layer the task names and flattens it into a catalog of atomic
facts. Nothing here is generated: every fact is a value read out of a file plus
its as-of date, unit and the exact path it came from. The answer builder
(`desk_questions.py`) may only put these numbers in prose; it re-validates each
against this catalog.

Fact record:
  {key, label, value, unit, as_of, source_path, group, stale}
group is the dotted selector used in kb/desk_questions.yaml (`facts:` list).
`stale` is true when as_of is more than 14 days older than the desk as_of (the
newest full-date as_of in the store); the builder prompt then says "as of <date>".

Also emits `citations`: a pool of verbatim candidate quotes pulled from files
that carry prose (case studies broker text, alert evidence, now-flags, cargo
provenance). The builder validates any quote it ships is a substring of the
cited file.

Run:  python -m kb.desk_facts            # writes kb/state/desk/facts.json
"""
from __future__ import annotations

import csv
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KB_SITE = ROOT / "data" / "kb_site"
OUT = ROOT / "kb" / "state" / "desk" / "facts.json"
STALE_DAYS = 14


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _facts() -> list[dict]:
    F: list[dict] = []

    def add(key, label, value, unit, as_of, src, group):
        s = str(src)
        if isinstance(src, Path):
            s = str(src.relative_to(ROOT)).replace("\\", "/")
        if any(f["key"] == key for f in F):  # e.g. Fearnleys raw A / raw B / published avg share a route id
            m = re.search(r"\(([^)]+)\)\s*$", str(label))
            tag = re.sub(r"[^a-z0-9]+", "_", (m.group(1) if m else str(len(F))).lower()).strip("_")
            key = f"{key}.{tag}"
        F.append({"key": key, "label": label, "value": value, "unit": unit,
                  "as_of": as_of, "source_path": s, "group": group})

    # ---------------------------------------------------------------- cycle
    cyc = _read_json(KB_SITE / "cycle.json")
    cyc_gen = (cyc.get("generated_utc") or "")[:10]
    for seg, s in cyc["segments"].items():
        g = f"cycle.{seg}"
        sp = "data/kb_site/cycle.json"
        add(f"cycle.{seg}.zone", f"{seg} cycle zone", s.get("zone"), "", cyc_gen, sp, g)
        add(f"cycle.{seg}.p_trough", f"{seg} P(trough)", s.get("P_trough"), "prob", cyc_gen, sp, g)
        add(f"cycle.{seg}.p_peak", f"{seg} P(peak)", s.get("P_peak"), "prob", cyc_gen, sp, g)
        bt = s.get("backtest") or {}
        if bt.get("fwd_6m_after_accumulate_avg_pct") is not None:
            add(f"cycle.{seg}.fwd6m_acc", f"{seg} fwd 6m after Accumulate", bt["fwd_6m_after_accumulate_avg_pct"], "%", cyc_gen, sp, g)
        if bt.get("fwd_6m_after_distribute_avg_pct") is not None:
            add(f"cycle.{seg}.fwd6m_dist", f"{seg} fwd 6m after Distribute", bt["fwd_6m_after_distribute_avg_pct"], "%", cyc_gen, sp, g)
        bd = bt.get("bdry_fwd") or {}
        dsig = bd.get("distribute") or []
        if dsig:
            vals = sorted(x["fwd_6m"] for x in dsig if x.get("fwd_6m") is not None)
            if vals:
                med = vals[len(vals) // 2]
                add(f"cycle.{seg}.bdry_fwd6m_dist_med", f"{seg} BDRY fwd 6m after Distribute (median, n={len(vals)})", round(med, 1), "%", cyc_gen, sp, g)
        drv = s.get("drivers") or []
        if drv:
            add(f"cycle.{seg}.drivers", f"{seg} top cycle drivers", "; ".join(drv[:3]), "", cyc_gen, sp, g)
        tp = s.get("turning_points") or {}
        if isinstance(tp, dict):
            troughs = tp.get("troughs") or []
            peaks = tp.get("peaks") or []
            if troughs:
                add(f"cycle.{seg}.last_trough", f"{seg} last trough", troughs[-1], "", cyc_gen, sp, g)
            if peaks:
                add(f"cycle.{seg}.last_peak", f"{seg} last peak", peaks[-1], "", cyc_gen, sp, g)

    # ---------------------------------------------------------------- health
    hlt = _read_json(KB_SITE / "health.json")
    hgen = (hlt.get("generated_utc") or "")[:10]
    for seg, s in hlt["segments"].items():
        g = f"health.{seg}"
        sp = "data/kb_site/health.json"
        aod = (hlt.get("as_of", {}).get("segments", {}) or {}).get(seg, hgen)
        add(f"health.{seg}.score", f"{seg} health score", s.get("score"), "pts", aod, sp, g)
        add(f"health.{seg}.regime", f"{seg} regime", s.get("regime"), "", aod, sp, g)
        add(f"health.{seg}.score_4w_chg", f"{seg} score 4w change", s.get("score_4w_chg"), "pts", aod, sp, g)
        pil = s.get("pillars") or {}
        for pk, pv in pil.items():
            if pv is not None:
                add(f"health.{seg}.pillar.{pk}", f"{seg} {pk} pctile", pv, "pct", aod, sp, g)

    # ---------------------------------------------------------------- ffa
    ffa = _read_json(ROOT / "data" / "ffa_live" / "latest.json")
    fdate = ffa.get("session_date", "")
    for segd in ffa.get("segments", []):
        g = f"ffa.{segd['key']}"
        sp = "data/ffa_live/latest.json"
        for t in segd.get("tenors", []):
            add(f"ffa.{segd['key']}.{t['name'].replace(' ', '_').lower()}",
                f"{segd['label']} FFA {t['name']}", t.get("price"), "USD/day", fdate, sp, g)

    # ---------------------------------------------------------------- etf
    etf = _read_json(ROOT / "data" / "etf" / "live_quotes.json")
    edate = (etf.get("updated_at_utc") or "")[:10]
    for sym in ("BDRY", "BWET"):
        q = (etf.get("quotes") or {}).get(sym)
        if not q:
            continue
        g = f"etf.{sym.lower()}"
        sp = "data/etf/live_quotes.json"
        add(f"etf.{sym.lower()}.price", f"{sym} price", q.get("price"), "USD", edate, sp, g)
        add(f"etf.{sym.lower()}.chg_pct", f"{sym} day change", q.get("change_percent"), "%", edate, sp, g)
        add(f"etf.{sym.lower()}.prev_close", f"{sym} prior close", q.get("previous_close"), "USD", edate, sp, g)

    # ---------------------------------------------------------------- indices (CSV)
    idx_map = {
        "cape": "cape_historical.csv", "panama": "panama_historical.csv",
        "supramax": "suprama_historical.csv", "handysize": "handysize_historical.csv",
        "bdiy": "bdiy_historical.csv", "cleantanker": "cleantanker_historical.csv",
        "dirtytanker": "dirtytanker_historical.csv",
    }
    for key, fn in idx_map.items():
        p = ROOT / "data" / "indices" / fn
        if not p.exists():
            continue
        rows = list(csv.reader(p.read_text(encoding="utf-8").splitlines()))
        rows = [r for r in rows if r and r[0] and r[0][0].isdigit()]
        if not rows:
            continue
        date, val = rows[-1][0], rows[-1][1]
        g = f"index.{key}"
        sp = f"data/indices/{fn}"
        try:
            v = float(str(val).replace(",", ""))
        except ValueError:
            v = None
        add(f"index.{key}.value", f"{key} index", v, "index pts", date, sp, g)
        # 4w ago (~20 trading days back)
        if len(rows) > 21:
            d4, v4 = rows[-21][0], rows[-21][1]
            try:
                v4f = float(str(v4).replace(",", ""))
                if v is not None and v4f:
                    add(f"index.{key}.chg_4w_pct", f"{key} index 4w change", round((v - v4f) / v4f * 100, 1), "%", date, sp, g)
            except ValueError:
                pass

    # ---------------------------------------------------------------- ssy
    ssy = _read_json(KB_SITE / "ssy_routes.json")
    for ix in ssy.get("indices", []):
        g = "index.ssy"
        sp = "data/kb_site/ssy_routes.json"
        add(f"index.ssy.{ix['basin'].lower()}", f"SSY {ix['basin']} index", ix.get("latest_index"), "index pts", ix.get("latest_date"), sp, g)
        if ix.get("change_4w") is not None:
            add(f"index.ssy.{ix['basin'].lower()}.chg4w", f"SSY {ix['basin']} 4w change", ix.get("change_4w"), "index pts", ix.get("latest_date"), sp, g)
    for r in ssy.get("routes", []):
        g = "ssy.routes"
        sp = "data/kb_site/ssy_routes.json"
        add(f"ssy.route.{r['route'].lower().replace(' ', '_').replace('/', '_')}",
            f"SSY {r['route']}", r.get("latest_value"), r.get("unit", "usd/tonne"),
            r.get("latest_date"), sp, g)

    # ---------------------------------------------------------------- case studies
    cs = _read_json(KB_SITE / "case_studies.json")
    cgen = (cs.get("generated_utc") or "")[:10]
    by_seg: dict[str, list] = {}
    for st in cs.get("studies", []):
        by_seg.setdefault(st.get("segment", ""), []).append(st)
    for seg, studies in by_seg.items():
        studies = [s for s in studies if s.get("date")]
        studies.sort(key=lambda s: s["date"])
        recent = studies[-1] if studies else None
        if not recent:
            continue
        g = f"case.{seg}"
        sp = "data/kb_site/case_studies.json"
        ra = recent.get("rate_around") or {}
        add(f"case.{seg}.latest_date", f"{seg} latest turn date", recent.get("date"), "", cgen, sp, g)
        add(f"case.{seg}.latest_type", f"{seg} latest turn type", recent.get("type"), "", cgen, sp, g)
        if ra.get("move_turn_to_plus13_pct") is not None:
            add(f"case.{seg}.latest_fwd13", f"{seg} move turn->+13w", ra.get("move_turn_to_plus13_pct"), "%", recent.get("date"), sp, g)
        if ra.get("move_minus13_to_turn_pct") is not None:
            add(f"case.{seg}.latest_prior13", f"{seg} move -13w->turn", ra.get("move_minus13_to_turn_pct"), "%", recent.get("date"), sp, g)

    # ---------------------------------------------------------------- sentiment
    sen = _read_json(KB_SITE / "sentiment.json")
    for seg, d in (sen.get("latest_segments") or {}).items():
        g = f"sentiment.{seg}"
        sp = "data/kb_site/sentiment.json"
        add(f"sentiment.{seg}.tone", f"{seg} broker tone (wk {d.get('week')})", d.get("tone_now"), "tone", d.get("week"), sp, g)
        add(f"sentiment.{seg}.n_brokers", f"{seg} brokers scored", d.get("n_brokers"), "n", d.get("week"), sp, g)
    for mega, d in (sen.get("latest_mega") or {}).items():
        g = f"sentiment.{mega}"
        sp = "data/kb_site/sentiment.json"
        add(f"sentiment.mega.{mega}.tone", f"{mega} mega tone (wk {d.get('week')})", d.get("tone_now"), "tone", d.get("week"), sp, g)
    # heatmap
    hm = sen.get("heatmap") or {}
    for src, segs in (hm.get("by_source") or {}).items():
        for seg, tv in segs.items():
            if tv is None:
                continue
            add(f"sentiment.heatmap.{src.lower().replace(' ', '_')}.{seg}",
                f"{src} {seg} tone ({hm.get('month')})", tv, "tone", hm.get("month"),
                "data/kb_site/sentiment.json", "sentiment.heatmap")
    # track record
    sen_asof = (sen.get("meta") or {}).get("max_date") or (sen.get("generated_utc") or "")[:10]
    for src, hz in (sen.get("track_record") or {}).items():
        for hkey, d in hz.items():
            add(f"sentiment.tr.{src.lower().replace(' ', '_')}.{hkey}",
                f"{src} hit rate {hkey}", d.get("hit_rate"), "rate", sen_asof,
                "data/kb_site/sentiment.json", "sentiment.track_record")
    # drivers
    for seg, drv in (sen.get("drivers") or {}).items():
        if drv:
            top = list(drv.items())[:5]
            add(f"sentiment.drivers.{seg}", f"{seg} broker driver frequency",
                "; ".join(f"{k} ({v})" for k, v in top), "", sen_asof, "data/kb_site/sentiment.json", "sentiment.drivers")

    # ---------------------------------------------------------------- scorecard
    sc = _read_json(KB_SITE / "scorecard.json")
    sgen = (sc.get("meta") or {}).get("built_at", "")[:10]
    ranked = sc.get("ranked_publishers") or []
    ranked = sorted(ranked, key=lambda r: -r.get("hit_rate", 0))
    for i, r in enumerate(ranked[:8]):
        add(f"scorecard.ranked.{i}",
            f"{r['publisher']} {r['segment']} hit rate (n={r['n']})",
            r.get("hit_rate"), "rate", sgen, "data/kb_site/scorecard.json", "scorecard.ranked")
    for i, r in enumerate((sc.get("recent_resolved") or [])[:5]):
        add(f"scorecard.recent.{i}",
            f"{r['publisher']} {r['segment']} call {r.get('published')} -> {r.get('actual')}",
            f"hit={r.get('hit')}", "", r.get("published"), "data/kb_site/scorecard.json", "scorecard.ranked")
    for i, r in enumerate((sc.get("open_calls") or [])[:5]):
        add(f"scorecard.open.{i}",
            f"OPEN: {r['publisher']} {r['segment']} {r.get('direction')} ({r.get('published')})",
            r.get("direction"), "", r.get("published"), "data/kb_site/scorecard.json", "scorecard.ranked")

    # ---------------------------------------------------------------- deals
    dl = _read_json(KB_SITE / "deals.json")
    dgen = (dl.get("meta") or {}).get("built_at", "")[:10]
    l12 = dl.get("latest_12_weeks") or {}
    for kind in ("sales", "newbuildings", "demolitions"):
        arr = l12.get(kind) or []
        if arr:
            last = arr[-1]
            tot = last.get("total") or {}
            add(f"deals.{kind}.count", f"{kind} last week count (wk {last.get('week')})", tot.get("count"), "n", last.get("date"), "data/kb_site/deals.json", f"deals.{kind}")
            add(f"deals.{kind}.median_price", f"{kind} median price (wk {last.get('week')})", tot.get("median_price_usd_m"), "USD m", last.get("date"), "data/kb_site/deals.json", f"deals.{kind}")
    # monthly series (last month) for sales/nb/demo
    mo = dl.get("monthly_5y") or {}
    mo_map = {"sales": "monthly_sales", "newbuildings": "monthly_nb", "demolitions": "monthly_demo"}
    for kind, gsafe in mo_map.items():
        arr = mo.get(kind) or []
        if arr:
            last = arr[-1]
            tot = last.get("total") or {}
            add(f"deals.{gsafe}.count", f"{kind} monthly count ({last.get('month')})", tot.get("count"), "n", last.get("month"), "data/kb_site/deals.json", f"deals.{gsafe}")
            add(f"deals.{gsafe}.median_price", f"{kind} monthly median price ({last.get('month')})", tot.get("median_price_usd_m"), "USD m", last.get("month"), "data/kb_site/deals.json", f"deals.{gsafe}")

    # ---------------------------------------------------------------- cargo
    cg = _read_json(ROOT / "data" / "cargo" / "cargo_frontend_summary.json")

    def _prov_asof(section):
        """The as-of a cargo_frontend_summary section declares for itself."""
        prov = (cg.get(section) or {}).get("provenance") or {}
        return prov.get("as_of") or prov.get("max_date") or (cg.get("metadata") or {}).get("as_of", "")

    def _last_series(d):
        if not isinstance(d, dict) or not d:
            return None, None
        ks = sorted(k for k in d if len(str(k)) == 7)
        return (ks[-1], d[ks[-1]]) if ks else (None, None)

    # iron ore
    lk, lv = _last_series(cg.get("pilbara_iron_ore", {}).get("pilbara_iron_ore_monthly_raw", {}))
    if lk:
        add("cargo.pilbara.iron_ore", f"Pilbara iron ore exports ({lk})", round(lv, 2), "Mt", lk, "data/cargo/cargo_frontend_summary.json", "cargo.pilbara")
    ld = cg.get("pilbara_iron_ore", {}).get("latest_destinations", {})
    if ld.get("total_reported_mt") is not None:
        add("cargo.pilbara.dest_total", f"Pilbara total reported to destinations ({ld.get('date')})", ld.get("total_reported_mt"), "Mt", ld.get("date"), "data/cargo/cargo_frontend_summary.json", "cargo.pilbara")
    if ld.get("china_share_pct") is not None:
        add("cargo.pilbara.china_share", f"Pilbara China share ({ld.get('date')})", ld.get("china_share_pct"), "%", ld.get("date"), "data/cargo/cargo_frontend_summary.json", "cargo.pilbara")
    # brazil
    for name, series in (cg.get("brazil_exports", {}).get("monthly_raw", {}) or {}).items():
        lk2, lv2 = _last_series(series)
        if lk2:
            add(f"cargo.brazil.{name.lower().replace(' ', '_')}", f"Brazil {name} exports ({lk2})", round(lv2, 2), "Mt", lk2, "data/cargo/cargo_frontend_summary.json", "cargo.brazil")
    # newcastle coal
    lk3, lv3 = _last_series(cg.get("newcastle_coal", {}).get("monthly_raw", {}))
    if lk3:
        add("cargo.newcastle.coal", f"Newcastle coal exports ({lk3})", round(lv3, 2), "Mt", lk3, "data/cargo/cargo_frontend_summary.json", "cargo.newcastle")
    # indonesia coal
    ic = cg.get("indonesia_coal", {})
    if ic.get("latest_volume_mt") is not None:
        add("cargo.indonesia.coal", f"Indonesia coal exports ({ic.get('latest_date')})", ic.get("latest_volume_mt"), "Mt", ic.get("latest_date"), "data/cargo/cargo_frontend_summary.json", "cargo.indonesia")
        if ic.get("yoy_pct") is not None:
            add("cargo.indonesia.yoy", f"Indonesia coal exports YoY ({ic.get('latest_date')})", ic.get("yoy_pct"), "%", ic.get("latest_date"), "data/cargo/cargo_frontend_summary.json", "cargo.indonesia")
    # grain (usda inspections latest)
    gi = cg.get("usda_grain_inspections", {})
    for grain, env in (gi.get("grain_envelopes") or {}).items():
        cur = env.get("current_week") if isinstance(env, dict) else None
        if cur is not None:
            add(f"cargo.usda.grain.{grain.lower()}", f"USDA {grain} inspections (current week)", cur, "units", _prov_asof("usda_grain_inspections"), "data/cargo/cargo_frontend_summary.json", "cargo.usda")
    ec = cg.get("usda_export_commitments", {}).get("top_destinations", {}) or {}
    for comm, dests in ec.items():
        if dests:
            d0 = dests[0]
            add(f"cargo.usda.commit.{comm.lower()}", f"USDA {comm} top dest {d0.get('country')} ({d0.get('as_of','')})",
                d0.get("share_pct"), "%", d0.get("as_of"), "data/cargo/cargo_frontend_summary.json", "cargo.usda")
    # us crude (envelope has weeks; find latest week value)
    uce = cg.get("us_crude_exports", {}).get("envelope", {})
    for wk in ("current_week", "latest", "latest_value"):
        if uce.get(wk) is not None:
            add("cargo.us_crude.latest", "US crude exports (latest week)", uce.get(wk), "kb/d", _prov_asof("us_crude_exports"), "data/cargo/cargo_frontend_summary.json", "cargo.us_crude")
            break
    # orderbook
    for cl in cg.get("fleet_orderbook", {}).get("classes", []) or []:
        seg = cl.get("vessel_segment", "")
        ob = cl.get("orderbook_to_fleet_pct")
        if ob is not None:
            add(f"cargo.orderbook.{seg.lower().replace(' ', '_').replace('(', '').replace(')', '')}",
                f"{seg} orderbook/fleet", ob, "%", _prov_asof("fleet_orderbook"), "data/cargo/cargo_frontend_summary.json", "cargo.orderbook")
    # corridors (top by fixture count). Read the standalone file the source_path names:
    # the copy embedded in cargo_frontend_summary.json lags it by a few fixtures.
    cfm = _read_json(ROOT / "data" / "cargo" / "commodity_flow_matrix.json")
    cfm_asof = (cfm.get("metadata") or {}).get("as_of", "")
    for i, c in enumerate((cfm.get("top_corridors") or [])[:6]):
        add(f"cargo.corridors.{i}", f"corridor {c.get('lane')}", c.get("fixture_count"), "fixtures", cfm_asof, "data/cargo/commodity_flow_matrix.json", "cargo.corridors")

    # LNG/LPG cargo: use gas port arrivals if present
    gpa = ROOT / "data" / "derived" / "gas_port_arrivals.json"
    if gpa.exists():
        try:
            g = _read_json(gpa)
            if isinstance(g, dict):
                for k in list(g.keys())[:6]:
                    pass
        except Exception:
            pass

    # ---------------------------------------------------------------- chokepoints
    chk = _read_json(ROOT / "data" / "congestion" / "chokepoint_geo_summary.json")
    cmeta = chk.get("meta", {})
    cgen2 = (cmeta.get("generated_at") or "")[:10]
    rr = cmeta.get("rerouting_crisis") or {}
    for k, lab, un in [("bab_el_mandeb_diverted_pct", "Bab el-Mandeb diverted", "%"),
                       ("suez_canal_diverted_pct", "Suez diverted", "%"),
                       ("cape_of_good_hope_surge_pct", "Cape of Good Hope volume surge", "%"),
                       ("implied_additional_voyage_days", "Extra voyage days", "days"),
                       ("implied_tonne_mile_expansion_pct", "Tonne-mile expansion", "%")]:
        if rr.get(k) is not None:
            add(f"chokepoint.rerouting.{k}", lab, rr.get(k), un, cgen2, "data/congestion/chokepoint_geo_summary.json", "chokepoint.rerouting")
    pr = cmeta.get("panama_recovery") or {}
    if pr:
        add("chokepoint.panama.current", "Panama current daily avg transits", pr.get("current_daily_avg"), "ships/day", cgen2, "data/congestion/chokepoint_geo_summary.json", "chokepoint.panama")
        add("chokepoint.panama.baseline", "Panama baseline daily transits", pr.get("baseline_daily"), "ships/day", cgen2, "data/congestion/chokepoint_geo_summary.json", "chokepoint.panama")
        add("chokepoint.panama.status", "Panama status", pr.get("status"), "", cgen2, "data/congestion/chokepoint_geo_summary.json", "chokepoint.panama")
    for c in chk.get("chokepoints", []):
        g = "chokepoint.list"
        sp = "data/congestion/chokepoint_geo_summary.json"
        if c.get("baseline_change_pct") is not None:
            add(f"chokepoint.{c['id']}.chg", f"{c.get('name')} transit change vs baseline", c.get("baseline_change_pct"), "%", c.get("latest_date"), sp, g)
        add(f"chokepoint.{c['id']}.status", f"{c.get('name')} status", c.get("disruption_status"), "", c.get("latest_date"), sp, g)

    # ---------------------------------------------------------------- port stress
    ps = _read_json(ROOT / "data" / "derived" / "port_stress_summary.json")
    pgen = (ps.get("metadata") or {}).get("updated", "")
    for k, v in (ps.get("summary") or {}).items():
        if isinstance(v, (int, float)):
            add(f"port_stress.summary.{k}", f"port stress {k}", v, "n", pgen, "data/derived/port_stress_summary.json", "port_stress.summary")
    hubs = sorted(ps.get("hubs", []), key=lambda h: h.get("zscore", 0))
    for i, h in enumerate(hubs[:5]):
        add(f"port_stress.hub.collapse.{i}", f"{h.get('name')} ({h.get('asset_class')}) congestion z", h.get("zscore"), "z", h.get("latest_date"), "data/derived/port_stress_summary.json", "port_stress.hubs")
    for i, h in enumerate(hubs[-3:]):
        add(f"port_stress.hub.surge.{i}", f"{h.get('name')} ({h.get('asset_class')}) congestion z", h.get("zscore"), "z", h.get("latest_date"), "data/derived/port_stress_summary.json", "port_stress.hubs")

    # ---------------------------------------------------------------- now
    nowp = KB_SITE / "library" / "now.json"
    if nowp.exists():
        now = _read_json(nowp)
        ngen = (now.get("meta") or {}).get("built_at", "")[:10]
        for seg, d in (now.get("segments") or {}).items():
            tone = (d.get("tone") or {})
            add(f"now.{seg.lower()}.tone_dir", f"{seg} 14d broker tone direction",
                tone.get("direction"), "", now.get("kb_through"), "data/kb_site/library/now.json", "now.segments")
            add(f"now.{seg.lower()}.calls", f"{seg} 14d broker calls",
                f"{tone.get('up')}up/{tone.get('down')}down/{tone.get('flat')}flat", "", now.get("kb_through"), "data/kb_site/library/now.json", "now.segments")

    # ---------------------------------------------------------------- alerts
    al = _read_json(KB_SITE / "alerts.json")
    agen = (al.get("generated_utc") or "")[:10]
    for i, a in enumerate(al.get("alerts", [])):
        add(f"alerts.all.{i}", f"alert {a.get('type')} {a.get('segment')}",
            a.get("title"), "", a.get("as_of"), "data/kb_site/alerts.json", "alerts.all")

    # ---------------------------------------------------------------- fearnleys dry routes
    fdr = ROOT / "data" / "derived" / "fearnleys_dry_routes_daily.json"
    if fdr.exists():
        fd = _read_json(fdr)
        for sid, s in (fd.get("series") or {}).items():
            pts = s.get("pts") or []
            if pts:
                last = pts[-1]
                ts = datetime.fromtimestamp(last[0] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                add(f"fearnleys.dry.{s.get('klass','').lower()}_{s.get('route','').lower().replace(' ', '_').replace('/', '_')}",
                    f"Fearnleys {s.get('label')}", last[1], s.get("unit", "usd/tonne"), ts,
                    "data/derived/fearnleys_dry_routes_daily.json", "fearnleys.dry")

    return F


def _citations() -> list[dict]:
    """Verbatim candidate quotes pulled from files that carry prose text.

    Each is a real substring of `source_path` (the builder re-validates before
    shipping). Used for the `citations` array — brokers' own words, alert
    evidence, now-flags.
    """
    C: list[dict] = []

    def add(title, publisher, date, src, quote):
        C.append({"title": title, "publisher": publisher, "date": date,
                  "path": src, "quote": " ".join((quote or "").split())})

    # case studies broker text
    cs = _read_json(KB_SITE / "case_studies.json")
    for st in cs.get("studies", []):
        seg = st.get("segment_label", st.get("segment"))
        for side in ("brokers_before", "brokers_after"):
            for b in st.get(side, [])[:1]:
                txt = b.get("text") or ""
                if txt:
                    add(f"{seg} {st.get('type')} case study ({st.get('date')}) — {b.get('source')}",
                        b.get("source", ""), b.get("date", st.get("date")),
                        "data/kb_site/case_studies.json", txt[:400])

    # alerts evidence
    al = _read_json(KB_SITE / "alerts.json")
    for a in al.get("alerts", []):
        for ev in a.get("evidence", [])[:1]:
            if ev:
                add(a.get("title"), "KB alerts", a.get("as_of"),
                    "data/kb_site/alerts.json", ev[:400])

    # now flags
    nowp = KB_SITE / "library" / "now.json"
    if nowp.exists():
        now = _read_json(nowp)
        for f in (now.get("flags") or [])[:10]:
            txt = f.get("summary") or ""
            if txt:
                add(f.get("series", "flag"), f.get("publisher", ""), f.get("date", ""),
                    "data/kb_site/library/now.json", txt[:400])

    return C


def _period_end(s) -> date | None:
    """Last day covered by an as_of label: YYYY-MM-DD, YYYY-MM or YYYY-Www."""
    s = str(s or "").strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return date.fromisoformat(s)
        if re.fullmatch(r"\d{4}-\d{2}", s):
            y, m = int(s[:4]), int(s[5:])
            return (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
        m = re.fullmatch(r"(\d{4})-W(\d{2})", s)
        if m:
            return date.fromisocalendar(int(m[1]), int(m[2]), 7)
    except ValueError:
        return None
    return None


def _flag_stale(facts: list[dict]) -> str:
    """Set fact["stale"]; return the desk as_of (newest full-date as_of, not future)."""
    today = datetime.now(timezone.utc).date()
    full = [d for d in (_period_end(f["as_of"]) for f in facts
                        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(f["as_of"] or "")))
            if d and d <= today]
    ref = max(full) if full else today
    for f in facts:
        end = _period_end(f["as_of"])
        f["stale"] = bool(end and (ref - end).days > STALE_DAYS)
    return ref.isoformat()


def build() -> dict:
    facts = _facts()
    desk_as_of = _flag_stale(facts)
    cites = _citations()
    return {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "desk_as_of": desk_as_of,
        "n_facts": len(facts),
        "n_citations": len(cites),
        "facts": facts,
        "citations": cites,
    }


def main():
    doc = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    # group summary
    groups: dict[str, int] = {}
    for f in doc["facts"]:
        groups[f["group"]] = groups.get(f["group"], 0) + 1
    print(f"facts: {doc['n_facts']}  citations: {doc['n_citations']}  -> {OUT}")
    print("groups:", ", ".join(f"{k}={v}" for k, v in sorted(groups.items())[:50]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
