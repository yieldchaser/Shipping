"""W11 layer tools: let `kb.ask` answer from EVERY layer of the KB site, with citations.

Seven read-only arms, each returning rows that carry a resolvable `site:<file>#<jsonpath>`
cite handle (see `tools.cite`):

1. `live`      — the latest numbers from the `data/` CSVs (Baltic indices, TC rates, FFA /
                 forward curves, SGX iron-ore, bunkers, scrappage, vessel valuations).
2. `sentiment` — `data/kb_site/sentiment.json` (broker tone per segment, how it moved,
                 which brokers, sibling `latest_mega` composites, publisher track record,
                 the mined wording `drivers`).
3. `cycle`     — `cycle.json` (zone, P(trough)/P(peak), turning points, backtest) +
                 `health.json` (0-100 score, regime, 4w change, pillars) + `alerts.json`
                 (live alerts, sentiment lead-lag reads).
4. `analogues` — `case_studies.json` (historical trough/peak analogues: has this happened
                 before, and what did brokers say before/after).
5. `links`     — `links.json` significant comovement/lead-lag rows (cross-source
                 connections) + the graph arm; `events`/`discovered_link` stay in tools.
6. `scorecard` — `scorecard.json` (rank brokers by their realised track record).
7. `library`   — `library/index.json` + per-publisher issue lists (latest issues).

Every arm reads the SITE export files (the same artefacts the website renders), never the
5 GB DuckDB. Files are cached by (path, mtime, size) so a run parses each once. Nothing is
invented: a value that is absent is reported as a reason string, never a fabricated number.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "data" / "kb_site"

# ---------------------------------------------------------------- json cache
_CACHE: dict = {}
_LOCK = threading.Lock()


def _load(rel: str) -> dict:
    """Load one site JSON by relative path, cached by (path, mtime_ns, size)."""
    p = SITE / rel
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        raise FileNotFoundError(f"site export missing: {rel}")
    with _LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return hit
    doc = json.loads(p.read_text(encoding="utf-8"))
    with _LOCK:
        _CACHE[key] = doc
    return doc


def _site_cite(rel: str, frag: str) -> str:
    return f"site:{rel}#{frag}"


# ---------------------------------------------------------------- segment map
# The site exports use leaf keys (`capesize`, `vlcc`, ...) plus composite keys
# (`dry_bulk`, `tanker`, `gas`, `all_shipping`). A leaf segment resolves to itself and,
# for the composite-only layers (cycle/health/sentiment-mega), to its family composite.
FAMILY = {
    "capesize": "dry_bulk", "panamax": "dry_bulk", "supramax": "dry_bulk", "handysize": "dry_bulk",
    "vlcc": "tanker", "suezmax": "tanker", "aframax": "tanker", "mr_clean": "tanker", "mr_lr": "tanker",
    "lng": "gas", "vlgc": "gas", "lpg": "gas",
    "container": "all_shipping", "dry_bulk": "dry_bulk", "tanker": "tanker", "gas": "gas",
    "all_shipping": "all_shipping",
}
ALIASES = {
    "mr": "mr_clean", "mr_lr": "mr_clean", "product": "mr_clean", "clean": "mr_clean",
    "crude": "tanker", "lpg": "vlgc", "gas": "gas",
    "dry": "dry_bulk", "bulk": "dry_bulk", "drybulk": "dry_bulk", "dry-bulk": "dry_bulk",
}


def norm_segment(segment: str | None) -> str:
    s = (segment or "").strip().lower().replace(" ", "_")
    return ALIASES.get(s, s)


def family_of(segment: str | None) -> str:
    return FAMILY.get(norm_segment(segment), norm_segment(segment))


# ---------------------------------------------------------------- 1. live
# label -> (path, date_col, value_col). Small CSV index files, read tail-only.
_INDEX_SERIES = {
    "capesize (BCI)": ("data/indices/cape_historical.csv", 0, 1),
    "panamax (BPI)": ("data/indices/panama_historical.csv", 0, 1),
    "supramax (BSI)": ("data/indices/suprama_historical.csv", 0, 1),
    "handysize (BHSI)": ("data/indices/handysize_historical.csv", 0, 1),
    "bdi (Bdry)": ("data/indices/bdiy_historical.csv", 0, 1),
    "clean tanker": ("data/indices/cleantanker_historical.csv", 0, 1),
    "dirty tanker": ("data/indices/dirtytanker_historical.csv", 0, 1),
    "baltic LNG gas": ("data/indices/blng_historical.csv", 0, 1),
    "baltic LPG gas": ("data/indices/blpg_historical.csv", 0, 1),
    "drewry WCI container": ("data/indices/drewry_wci_historical.csv", 0, 1),
    "FBX container": ("data/indices/fbx_historical.csv", 0, 1),
    "baltic BAI": ("data/indices/bai_historical.csv", 0, 1),
}
_SEG_HINT = {
    "capesize": ["capesize", "iron ore"],
    "panamax": ["panamax", "Bdry"],
    "supramax": ["supramax"],
    "handysize": ["handysize"],
    "vlcc": ["dirty", "tanker", "forward"],
    "suezmax": ["dirty", "tanker", "forward"],
    "aframax": ["dirty", "tanker", "forward"],
    "mr_clean": ["clean", "tanker"],
    "lng": ["LNG", "gas"],
    "vlgc": ["LPG", "gas"],
    "container": ["container", "WCI", "FBX"],
    "dry_bulk": ["capesize", "panamax", "supramax", "handysize", "iron ore", "Bdry"],
    "tanker": ["tanker", "forward"],
    "gas": ["LNG", "LPG", "gas"],
    "all_shipping": list(_INDEX_SERIES),
}
# Which derived-CSV columns belong to a segment (None = keep all, e.g. all_shipping).
_COL_KEEP = {
    "capesize": {"capesize_1y_tc", "capesize_1y_avg", "cfr_62", "cfr_65", "vlsfo_price_usd_mt",
                 "hsfo_price_usd_mt", "hi5_spread_usd_mt", "dry_india", "dry_bangla", "dry_pak",
                 "dry_turkey"},
    "panamax": {"panamax_1y_tc", "panamax_1y_avg", "dry_india", "dry_bangla", "dry_pak", "dry_turkey"},
    "supramax": {"supramax_1y_tc", "supramax_1y_avg", "dry_india", "dry_bangla", "dry_pak",
                 "dry_turkey"},
    "handysize": {"handysize_1y_tc", "handysize_1y_avg", "dry_india", "dry_bangla", "dry_pak",
                  "dry_turkey"},
    "vlcc": {"vlcc_1y_tc", "vlcc_1y"},
    "suezmax": {"suezmax_1y_tc", "suezmax_1y"},
    "aframax": {"aframax_1y_tc", "aframax_1y"},
    "mr_clean": {"mr_1y_tc"},
    "lng": {"lngc_174k_7y_tc", "lngc_174k_10y_tc"},
    "vlgc": {"vlgc_spot", "mgc_spot"},
    "container": set(),
    "dry_bulk": {"capesize_1y_tc", "capesize_1y_avg", "panamax_1y_tc", "panamax_1y_avg",
                 "supramax_1y_tc", "supramax_1y_avg", "handysize_1y_tc", "handysize_1y_avg",
                 "cfr_62", "cfr_65", "dry_india", "dry_bangla", "dry_pak", "dry_turkey"},
    "tanker": {"vlcc_1y_tc", "suezmax_1y_tc", "aframax_1y_tc", "mr_1y_tc", "vlcc_1y", "suezmax_1y",
               "aframax_1y"},
    "gas": {"lngc_174k_7y_tc", "lngc_174k_10y_tc", "vlgc_spot", "mgc_spot"},
    "all_shipping": None,
}
# derived CSVs (small); (path, date_col, value_cols, unit)
_DERIVED = {
    "intermodal TC rates": ("data/derived/intermodal_tc_rates.csv", "date",
                            ["capesize_1y_tc", "panamax_1y_tc", "supramax_1y_tc", "handysize_1y_tc",
                             "vlcc_1y_tc", "suezmax_1y_tc", "aframax_1y_tc", "mr_1y_tc"], "usd/day"),
    "fearnleys TC rates": ("data/derived/time_charter_rates_fearnleys.csv", "date",
                           ["capesize_1y_avg", "panamax_1y_avg", "supramax_1y_avg", "handysize_1y_avg",
                            "vlcc_1y", "suezmax_1y", "aframax_1y"], "usd/day"),
    "iron ore 62% CFR": ("data/derived/iron_ore_restocking.csv", "date", ["cfr_62", "cfr_65"], "usd/t"),
    "bunker VLSFO/Hi5 spreads": ("data/derived/bunker_fuel_spreads.csv", None,
                                 ["vlsfo_price_usd_mt", "hsfo_price_usd_mt", "hi5_spread_usd_mt"], "usd/mt"),
    "scrappage prices": ("data/derived/scrappage_prices.csv", "date",
                         ["dry_india", "dry_bangla", "dry_pak", "dry_turkey"], "usd/ldt"),
    "vessel valuations": ("data/derived/vessel_valuations.csv", "date", ["valuation_usd_m"], "usd m"),
    "snapshot date": ("data/derived/intermodal_tc_rates.csv", "date", [], ""),
}


def _tail_lines(p: Path, n: int) -> list[str]:
    """Last `n` non-empty lines without loading the whole file (bounded byte read)."""
    try:
        with p.open("rb") as fh:
            fh.seek(0, 2)
            end = fh.tell()
            back = min(end, 65536)
            fh.seek(end - back)
            chunk = fh.read().decode("utf-8", "replace")
    except FileNotFoundError:
        return []
    lines = [ln for ln in chunk.splitlines() if ln.strip()]
    return lines[-n:]


def _header(p: Path) -> list[str]:
    try:
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                if ln.strip():
                    return [c.strip() for c in ln.rstrip("\n").split(",")]
    except FileNotFoundError:
        return []
    return []


def _csv_last(path: Path) -> dict[str, str] | None:
    """Last data row of a CSV as {header: value}. Header read from the file top (the tail
    chunk may start mid-row), values from the tail."""
    lines = _tail_lines(path, 2)
    header = _header(path)
    if not lines or not header:
        return None
    row = lines[-1].split(",")
    return dict(zip(header, row))


def _f(x) -> float | None:
    try:
        return float(str(x).replace(",", "").replace("%", "").replace("+", "").strip())
    except (TypeError, ValueError):
        return None


def live(segment: str | None = None, as_of: str | None = None) -> dict:
    """Latest values from the live `data/` CSVs, filtered to the segment's family."""
    seg = norm_segment(segment)
    hints = _SEG_HINT.get(seg, _SEG_HINT.get(family_of(seg), []))
    keep = _COL_KEEP.get(seg)  # None = keep every column of the CSV
    rows = []
    for label, (rel, dcol, vcol) in _INDEX_SERIES.items():
        if hints and not any(h.lower() in label.lower() for h in hints):
            continue
        last = _csv_last(ROOT / rel)
        if not last:
            continue
        kd, kv = list(last.keys())[dcol], list(last.keys())[vcol]
        rows.append({"label": label, "date": last.get(kd), "value": _f(last.get(kv)),
                     "unit": "index", "path": rel,
                     "cite": _site_cite("", f"live:{rel}")})
    for label, (rel, dcol, vcols, unit) in _DERIVED.items():
        if not vcols:
            continue
        last = _csv_last(ROOT / rel)
        if not last:
            continue
        for vc in vcols:
            if vc not in last:
                continue
            if keep is not None and vc not in keep:
                continue
            val = _f(last.get(vc))
            if val is None:
                continue
            rows.append({"label": f"{label}: {vc}", "date": last.get(dcol) if dcol else None,
                         "value": val, "unit": unit, "path": rel,
                         "cite": _site_cite("", f"live:{rel}#{vc}")})
    # forward curves (small): SGX iron ore + tanker FFA front month
    fwd = []
    io = _csv_last(ROOT / "data/commodities/sgx_iron_ore_forward_curve.csv")
    if io and (not hints or any(h.lower() in "iron ore sgx fef" for h in hints)):
        v = _f(io.get("fef_settle"))
        if v is not None:
            fwd.append({"label": "SGX iron ore FEF (latest tenor)", "date": io.get("date"),
                        "value": v, "unit": "usd/t",
                        "cite": _site_cite("", "live:data/commodities/sgx_iron_ore_forward_curve.csv")})
    tf = _tail_lines(ROOT / "data/derived/tanker_forward_curves.csv", 1)
    if tf:
        d = dict(zip(_header(ROOT / "data/derived/tanker_forward_curves.csv"), tf[-1].split(",")))
        if not hints or any(h.lower() in "forward ffa tanker" for h in hints):
            fwd.append({"label": "tanker FFA (latest curve month)", "date": d.get("snapshot_date"),
                        "value": _f(d.get("vlcc_td3c")), "unit": "usd/day",
                        "cite": _site_cite("", "live:data/derived/tanker_forward_curves.csv")})
    return {"segment": seg, "as_of": as_of, "series": rows[:24], "forwards": fwd,
            "n_series": len(rows)}


# ---------------------------------------------------------------- 2. sentiment
def sentiment(segment: str | None = None, weeks: int = 8) -> dict:
    """Broker tone per segment: latest, recent history, mega composites, drivers, track record."""
    doc = _load("sentiment.json")
    seg = norm_segment(segment)
    series = doc.get("segments", {}).get(seg) or []
    latest = doc.get("latest_segments", {}).get(seg)
    moved = None
    if len(series) >= weeks + 1:
        recent = series[-weeks:]
        first, last = recent[0].get("tone_now"), recent[-1].get("tone_now")
        if first is not None and last is not None:
            moved = round(float(last) - float(first), 4)
    mega = doc.get("latest_mega", {}).get(family_of(seg))
    drivers = doc.get("drivers", {}).get(seg, {})
    top_drivers = sorted(drivers.items(), key=lambda kv: -kv[1])[:6] if isinstance(drivers, dict) else []
    # best-track-record brokers among the sources that speak to this segment
    tr = doc.get("track_record", {})
    ranked = []
    for pub, rec in (tr or {}).items():
        h = (rec or {}).get("t+4w", {})
        if h.get("hit_rate") is not None and h.get("n_weeks"):
            ranked.append({"publisher": pub, "hit_rate_4w": h["hit_rate"], "n_weeks": h["n_weeks"]})
    ranked.sort(key=lambda r: -r["hit_rate_4w"])
    return {
        "segment": seg, "family": family_of(seg),
        "latest": latest, "moved_over_recent": moved, "weeks": weeks,
        "history": [{"week": r.get("week"), "tone_now": r.get("tone_now"),
                     "outlook": r.get("outlook")} for r in series[-weeks:]],
        "mega": mega, "drivers": [{"phrase": p, "n": n} for p, n in top_drivers],
        "best_track_record": ranked[:5],
        "meta": {"n_units": (doc.get("meta") or {}).get("n_units"),
                 "max_date": (doc.get("meta") or {}).get("max_date")},
        "cite": _site_cite("sentiment.json", f"segments.{seg}"),
        "cite_mega": _site_cite("sentiment.json", f"latest_mega.{family_of(seg)}"),
        "cite_drivers": _site_cite("sentiment.json", f"drivers.{seg}"),
    }


# ---------------------------------------------------------------- 3. cycle/health/alerts
def cycle(segment: str | None = None) -> dict:
    """Cycle position: zone, P(trough)/P(peak), turning points, backtest + health + alerts."""
    seg = norm_segment(segment)
    cy = _load("cycle.json").get("segments", {})
    he = _load("health.json")
    al = _load("alerts.json")
    key = seg if seg in cy else family_of(seg)
    c = cy.get(key) or {}
    h = he.get("segments", {}).get(key) or {}
    seg_alerts = [a for a in (al.get("alerts") or [])
                  if a.get("segment") in (seg, key, family_of(seg))]
    leads = (al.get("sentiment_leads") or {}).get(seg) or (al.get("sentiment_leads") or {}).get(key)
    return {
        "segment": seg, "cycle_key": key,
        "cycle": {"label": c.get("label"), "zone": c.get("zone"), "P_trough": c.get("P_trough"),
                  "P_peak": c.get("P_peak"), "drivers": c.get("drivers"),
                  "turning_points": c.get("turning_points"),
                  "backtest": {k: v for k, v in (c.get("backtest") or {}).items()
                               if k in ("n_troughs", "n_peaks", "pending_signals")}} if c else None,
        "health": {"score": h.get("score"), "regime": h.get("regime"),
                   "score_4w_chg": h.get("score_4w_chg"), "pillars": h.get("pillars"),
                   "n_missing_pillars": h.get("n_missing_pillars")} if h else None,
        "alerts": [{"id": a.get("id"), "type": a.get("type"), "severity": a.get("severity"),
                    "title": a.get("title"), "detail": a.get("detail"), "as_of": a.get("as_of")}
                   for a in seg_alerts],
        "sentiment_lead": leads,
        "as_of": (he.get("as_of", {}).get("segments", {}) or {}).get(key),
        "cite_cycle": _site_cite("cycle.json", f"segments.{key}"),
        "cite_health": _site_cite("health.json", f"segments.{key}"),
        "cite_alerts": _site_cite("alerts.json", "alerts"),
    }


# ---------------------------------------------------------------- 4. analogues
def analogues(segment: str | None = None, turn: str | None = None, limit: int = 4) -> dict:
    """Historical trough/peak analogues for the segment: the moves and what brokers said."""
    doc = _load("case_studies.json")
    seg = norm_segment(segment)
    fam = family_of(seg)
    out = []
    for s in doc.get("studies", []):
        if s.get("segment") not in (seg, fam):
            continue
        if turn and s.get("type") != turn:
            continue
        ra = s.get("rate_around") or {}
        out.append({
            "segment": s.get("segment"), "type": s.get("type"), "date": s.get("date"),
            "level_at_turn": ra.get("level_at_turn"),
            "move_into_turn_pct": ra.get("move_minus13_to_turn_pct"),
            "move_after_turn_pct": ra.get("move_turn_to_plus13_pct"),
            "brokers_before": [{"date": b.get("date"), "source": b.get("source"),
                                "text": (b.get("text") or "")[:240]}
                               for b in (s.get("brokers_before") or [])[:2]],
            "brokers_after": [{"date": b.get("date"), "source": b.get("source"),
                               "text": (b.get("text") or "")[:240]}
                              for b in (s.get("brokers_after") or [])[:1]],
        })
    out.sort(key=lambda r: r.get("date") or "", reverse=True)
    return {"segment": seg, "n_studies_total": doc.get("n_studies"), "studies": out[:limit],
            "cite": _site_cite("case_studies.json", "studies")}


# ---------------------------------------------------------------- 5. links
def links(segment: str | None = None, limit: int = 6) -> dict:
    """Significant cross-source comovement / lead-lag links relevant to the segment."""
    doc = _load("links.json")
    seg = norm_segment(segment)
    fam = family_of(seg)
    out = []
    for l in doc.get("links", []):
        blob = f"{l.get('a', {}).get('name', '')} {l.get('b', {}).get('name', '')} " \
               f"{l.get('a', {}).get('family', '')} {l.get('b', {}).get('family', '')}".lower()
        if seg and seg not in blob and fam not in blob and seg.split("_")[0] not in blob:
            continue
        out.append({"link_id": l.get("link_id"), "kind": l.get("kind"),
                    "a": l.get("a"), "b": l.get("b"), "stat": l.get("stat"),
                    "q_value": l.get("q_value"), "lag_months": l.get("lag_months"),
                    "n": l.get("n"), "window_from": l.get("window_from"),
                    "window_to": l.get("window_to")})
    out.sort(key=lambda r: -abs(r.get("stat") or 0))
    return {"segment": seg, "n_kept": (doc.get("meta") or {}).get("kept"),
            "n_significant": ((doc.get("meta") or {}).get("source_counts") or {}).get("significant_links"),
            "links": out[:limit], "cite": _site_cite("links.json", "links")}


# ---------------------------------------------------------------- 6. scorecard
def scorecard(segment: str | None = None, limit: int = 6) -> dict:
    """Rank brokers by realised track record, overall and for this segment."""
    doc = _load("scorecard.json")
    seg = norm_segment(segment)
    fam = family_of(seg)
    seg_rows = [r for r in doc.get("by_publisher_segment", [])
                if r.get("segment") in (seg, fam) and (r.get("n") or 0) >= 10]
    seg_rows.sort(key=lambda r: -((r.get("wilson_95_ci") or [0])[0]))
    overall = sorted(doc.get("ranked_publishers", []),
                     key=lambda r: -((r.get("wilson_95_ci") or [0])[0]))[:limit]
    return {
        "segment": seg, "meta": doc.get("meta"),
        "by_segment": [{"publisher": r.get("publisher"), "n": r.get("n"), "hits": r.get("hits"),
                        "hit_rate": r.get("hit_rate"), "wilson_95_ci": r.get("wilson_95_ci")}
                       for r in seg_rows[:limit]],
        "overall_top": overall,
        "n_recent_resolved": len(doc.get("recent_resolved", [])),
        "cite": _site_cite("scorecard.json", "ranked_publishers"),
    }


# ---------------------------------------------------------------- 7. library
_LIB_CITE = {}
def _slug_map() -> dict:
    doc = _load("library/index.json")
    return doc.get("publishers", {})


def library(segment: str | None = None, publisher: str | None = None, limit: int = 4) -> dict:
    """Latest issues per publisher (Library summaries), optionally filtered by publisher name."""
    idx = _load("library/index.json")
    pubs = idx.get("publishers", {})
    want = (publisher or "").strip().lower().replace(" ", "_")
    out = []
    for slug, meta in pubs.items():
        if want and want not in slug and want not in (meta.get("name") or "").lower().replace(" ", "_"):
            continue
        series = meta.get("series", {})
        latest = None
        latest_d = ""
        for sv, sm in series.items():
            if (sm.get("latest") or "") > latest_d:
                latest_d = sm.get("latest")
                latest = sv
        out.append({"publisher": meta.get("name") or slug, "slug": slug,
                    "doc_count": meta.get("doc_count"), "latest_series": latest,
                    "latest_issue": latest_d,
                    "n_series": len(series)})
    out.sort(key=lambda r: r.get("latest_issue") or "", reverse=True)
    return {"publisher": publisher, "n_publishers": (idx.get("counts") or {}).get("publishers"),
            "publishers": out[:limit], "meta": idx.get("meta"),
            "cite": _site_cite("library/index.json", "publishers")}
