"""Broker Library index: every source document grouped publisher -> report series -> issue.

Reads kb/state/kb.duckdb (read-only). Books are excluded (doc_type='book' / public_ok=False
/ the corpus/books paths). For each doc we record:
  - title, date (published_at), period (period_from..period_to), doc_type
  - md_link   (GitHub blob URL of the extracted MD)  -- only when git-tracked
  - src_link  (GitHub blob URL of the original PDF/HTML) -- only when git-tracked
  - pages / words (frontmatter pages, word_count, or measured from chunk tokens)
  - segments covered (frontmatter sector/desk/vessel_class + section heading keywords)
  - public_ok

Output:
    data/kb_site/library/index.json                publishers -> series -> counts/date/latest
    data/kb_site/library/<publisher_slug>.json     issues with links + segments (no summaries)
    data/kb_site/library/_series_map.json          series detection per publisher (debug)

The summary pass (kb/library_summarize.py) merges into these shards later.
Shards are paginated by year when a single publisher file would exceed ~1.4 MB raw.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.site_export import OUT, connect, kb_through, meta_block, write_json

LIB_DIR = OUT / "library"
BLOB = "https://github.com/yieldchaser/Shipping/blob/main/"

# Books to exclude no matter what (the 12 corpus/books MDs; also mirrored in data/extracted/md/books).
BOOK_MARKERS = ("corpus/books/", "/books/", "business_of_shipping_kendall",
                "freight_rate_modelling_review", "lloyds_maritime_atlas",
                "maritime_economics_macro", "maritime_economics_stopford",
                "sea_and_civilization", "secondhand_bulker_predictability",
                "shipping_business_unwrapped", "shipping_finance_handbook",
                "shipping_man_mccleery", "types_of_ships_lesson2",
                "worlds_key_industry_harlaftis")

# Canonical vessel/segment taxonomy used by the UI filters.
SEGMENT_ORDER = ["Capesize", "Panamax", "Supramax", "Handysize", "VLCC", "Suezmax",
                 "Aframax", "LR2", "LR1", "MR", "LNG", "LPG", "Container", "Offshore",
                 "Coaster", "S&P", "Newbuilding", "Demolition", "Crude", "Clean",
                 "Iron Ore"]

# (regex, canonical segment) applied to UPPERCASED section heading text.
SEGMENT_HEADING_RULES = [
    (re.compile(r"\bCAPESIZE\b"), "Capesize"),
    (re.compile(r"\bPANAMAX\b|\bKAMSARMAX\b"), "Panamax"),
    (re.compile(r"\bSUPRAMAX\b|\bULTRAMAX\b"), "Supramax"),
    (re.compile(r"\bHANDYSIZE\b|\bHANDY SIZE\b"), "Handysize"),
    (re.compile(r"\bVLCC\b"), "VLCC"),
    (re.compile(r"\bSUEZMAX\b"), "Suezmax"),
    (re.compile(r"\bAFRAMAX\b"), "Aframax"),
    (re.compile(r"\bLR2\b"), "LR2"),
    (re.compile(r"\bLR1\b"), "LR1"),
    (re.compile(r"\bMR\b"), "MR"),
    (re.compile(r"\bLNG\b"), "LNG"),
    (re.compile(r"\bLPG\b|\bVLGC\b"), "LPG"),
    (re.compile(r"\bCONTAINER\b|\bBOX\b"), "Container"),
    (re.compile(r"\bOFFSHORE\b"), "Offshore"),
    (re.compile(r"\bCOASTER\b|\bCOASTAL\b"), "Coaster"),
    (re.compile(r"\bNEWBUILD(?:ING)?\b"), "Newbuilding"),
    (re.compile(r"\bDEMOLITION\b|\bRECYCLING\b|\bSCRAP\b"), "Demolition"),
    (re.compile(r"\bSALE\b|\bS&P\b|\bSECONDHAND\b"), "S&P"),
    (re.compile(r"\bIRON ORE\b|\bMMI\b"), "Iron Ore"),
]

# segment words that a single heading match also implies (crude tanker desks)
_CRUDE = ("VLCC", "Suezmax", "Aframax")
_CLEAN = ("LR2", "LR1", "MR")

# publisher display name -> slug
PUBLISHER_SLUG = {
    "Fearnleys": "fearnleys", "Breakwave Advisors": "breakwave",
    "Baltic Exchange": "baltic", "Metals Market Index (MMi)": "mmi",
    "Poten & Partners": "poten", "Drewry Maritime Research": "drewry",
    "Alibra Shipping Limited": "alibra", "SSY (Simpson Spence Young)": "ssy",
    "The Signal Group": "signal", "GMS Inc.": "gms",
    "Xclusiv Shipbrokers Inc.": "xclusiv", "Gibson Shipbrokers": "gibson",
    "Athenian Shipbrokers S.A.": "athenian", "Intermodal Shipbrokers": "intermodal",
    "VesselsValue (via Hellenic Shipping News)": "vesselsvalue",
    "Advanced Shipping & Trading": "advanced_shipping",
    "Affinity Shipbrokers": "affinity", "Banchero Costa": "banchero",
    "Best Oasis Limited": "best_oasis", "Agora Shipbroking Corporation": "agora",
    "Star Asia Shipbroking": "star_asia", "Clarksons Hellas": "clarksons",
    "Seasure Shipbroking (Blue Report, valuations by VesselsValue)": "seasure",
    "ISM Coasters & Mini-Bulkers": "ism", "International Seaways, Inc.": "insw",
    "Dorian LPG Ltd.": "dorian", "Seabrokers Chartering": "seabrokers",
    "Genco Shipping & Trading Ltd": "genco", "Vale S.A.": "vale",
    "SFL Corporation Ltd": "sfl", "TORM plc": "torm", "Lion Shipbrokers": "lion",
    "Ardmore Shipping Corp": "ardmore", "Rio Tinto plc": "rio_tinto",
    "Navigator Holdings Ltd.": "navigator", "BHP Group Ltd": "bhp",
    "Star Bulk Carriers Corp.": "star_bulk", "Nordic American Tankers Ltd": "nat",
    "Seanergy Maritime Holdings Corp.": "seanergy", "Scorpio Tankers Inc.": "scorpio",
    "Safe Bulkers, Inc.": "safe_bulkers", "DHT Holdings, Inc.": "dht",
    "Diana Shipping Inc.": "diana", "Globus Maritime Ltd": "globus",
    "Teekay Tankers Ltd.": "teekay", "Frontline plc": "frontline",
    "Castor Maritime Inc.": "castor", "Golden Ocean Group Ltd": "golden_ocean",
    "Tsakos Energy Navigation Ltd": "ten", "EuroDry Ltd.": "eurodry",
    "Okeanis Eco Tankers Corp.": "okeanis", "Shanghai Metals Market (SMM)": "smm",
}


def _tracked_paths() -> set[str]:
    out = subprocess.run(["git", "ls-files"], capture_output=True, text=True, cwd=ROOT)
    return set(out.stdout.split())


def is_book(doc: dict) -> bool:
    if doc.get("doc_type") == "book":
        return True
    if doc.get("public_ok") is False:
        return True
    p = (doc.get("path") or "") + (doc.get("source_file") or "")
    return any(m in p for m in BOOK_MARKERS)


def _slug(publisher: str) -> str:
    return PUBLISHER_SLUG.get(publisher, re.sub(r"[^a-z0-9]+", "_", publisher.lower()).strip("_"))


def _norm_title(title: str) -> str:
    t = re.sub(r"\s+", " ", (title or "")).strip()
    # strip trailing year/week markers so series names group
    return t


def detect_series(path: str, title: str, publisher: str, frontmatter: dict) -> str:
    """Return a report-series label for a doc (e.g. 'Star Asia Weekly', 'Baltic Dry')."""
    t = (title or "").strip()
    p = path or ""
    fm = frontmatter or {}
    low = (p + " " + t).lower()

    if publisher == "Fearnleys":
        if "/voice/" in p:
            desk = fm.get("desk") or ""
            d = str(desk).title()
            if d:
                return f"Fearnleys Voice · {d}"
            # path: .../voice/<group>/<desk>/
            parts = [x for x in p.split("/") if x]
            if "voice" in parts:
                i = parts.index("voice")
                desk = parts[i + 2] if len(parts) > i + 2 else (parts[i + 1] if len(parts) > i + 1 else "")
                return f"Fearnleys Voice · {desk.replace('_',' ').title()}"
            return "Fearnleys Voice"
        if fm.get("category") == "market_report" or "weekly report" in low or "week " in low:
            return "Fearnleys Weekly"
        return "Fearnleys Weekly"
    if publisher == "Breakwave Advisors":
        if "/insights/" in p:
            return "Breakwave Insights"
        if "/drybulk/" in p:
            return "Breakwave Dry Bulk"
        if "/tankers/" in p:
            return "Breakwave Tankers"
        return "Breakwave"
    if publisher == "Baltic Exchange":
        for sub in ("container", "dry", "gas", "tanker", "ningbo"):
            if f"/{sub}/" in p:
                return f"Baltic {sub.capitalize()}"
        return "Baltic"
    if publisher == "The Signal Group":
        sec = fm.get("section") or ("monitors" if "/monitors/" in p else "newsroom")
        cat = fm.get("category") or ""
        if "commodity radar" in low or cat == "Major Bulk" or cat == "Minor Bulk":
            return "Signal Commodity Radar"
        if sec == "monitors":
            return "Signal Monitors"
        return "Signal Newsroom"
    if publisher == "Drewry Maritime Research":
        if "/ais/" in p or fm.get("category") == "ais_analytics":
            vc = fm.get("vessel_class") or ""
            sec = fm.get("sector") or ""
            if vc:
                return f"Drewry AIS · {sec or ''} {vc}".strip().replace("  ", " ")
            return "Drewry AIS"
        if "/opinions/" in p or "opinion" in low:
            return "Drewry Opinions"
        return "Drewry"
    if publisher == "Metals Market Index (MMi)" or publisher == "Shanghai Metals Market (SMM)":
        if publisher == "Shanghai Metals Market (SMM)":
            return "SMM Iron Ore Daily"
        return "MMi Iron Ore Daily"
    if publisher == "Alibra Shipping Limited":
        if "/dry_charter/" in p or "dry" in low:
            return "Alibra Dry TC"
        if "/tanker_charter/" in p or "tanker" in low:
            return "Alibra Tanker TC"
        return "Alibra"
    if publisher == "VesselsValue (via Hellenic Shipping News)":
        return "VV Weekly Valuations"
    if publisher == "GMS Inc.":
        return "GMS Weekly Demolition"
    if publisher == "Athenian Shipbrokers S.A.":
        return "Athenian Demolition"
    if publisher == "Best Oasis Limited":
        return "Best Oasis Recycling"
    if publisher == "Clarksons Hellas":
        return "Clarksons Hellas S&P"
    if publisher == "Seasure Shipbroking (Blue Report, valuations by VesselsValue)" or "/carriers/" in p:
        return "Carriers S&P"
    if publisher == "SSY (Simpson Spence Young)":
        if "pacific" in low:
            return "SSY Pacific Capesize"
        return "SSY Atlantic Capesize"
    if publisher == "Agora Shipbroking Corporation":
        return "Agora Indicators"
    if publisher == "ISM Coasters & Mini-Bulkers":
        return "ISM Coasters"
    if publisher == "Seabrokers Chartering":
        return "Seabrokers Monthly"
    if publisher == "Lion Shipbrokers":
        return "Lion Weekly"
    if publisher == "Intermodal Shipbrokers":
        return "Intermodal Weekly"
    if publisher == "Gibson Shipbrokers":
        return "Gibson Weekly"
    if publisher == "Affinity Shipbrokers":
        return "Affinity Tanker Weekly"
    if publisher == "Advanced Shipping & Trading":
        return "Advanced Weekly"
    if publisher == "Xclusiv Shipbrokers Inc.":
        return "Xclusiv Weekly"
    if publisher == "Poten & Partners":
        return "Poten Tanker Opinion"
    if publisher == "Banchero Costa":
        return "Banchero Weekly"
    # SEC filings group by form
    if doc_type := (frontmatter or {}).get("doc_type"):
        pass
    if "10-K" in (p or ""):
        return "SEC 10-K"
    if "10-Q" in (p or ""):
        return "SEC 10-Q"
    if "20-F" in (p or ""):
        return "SEC 20-F"
    if "6-K" in (p or ""):
        return "SEC 6-K"
    if "8-K" in (p or ""):
        return "SEC 8-K"
    return "Other"


def segments_from_heading(path: str, title: str, fm: dict, headings: list[str]) -> list[str]:
    """Segments covered by a doc, from frontmatter + section headings."""
    segs: list[str] = []
    fm = fm or {}
    # frontmatter vessel_class / sector / desk
    for key in ("vessel_class", "sector", "desk", "category"):
        v = fm.get(key)
        if not v:
            continue
        u = str(v).upper()
        for rx, seg in SEGMENT_HEADING_RULES:
            if rx.search(u) and seg not in segs:
                segs.append(seg)
    # path hints
    u = (path + " " + title).upper()
    if "/DRY/" in u or "DRY BULK" in u:
        pass
    for rx, seg in SEGMENT_HEADING_RULES:
        if rx.search(u) and seg not in segs:
            segs.append(seg)
    # section headings
    for h in headings:
        if not h:
            continue
        uh = h.upper()
        for rx, seg in SEGMENT_HEADING_RULES:
            if rx.search(uh) and seg not in segs:
                segs.append(seg)
    # implied clean/crude groups
    if any(s in segs for s in _CRUDE) and "Crude" not in segs:
        segs.append("Crude")
    if any(s in segs for s in _CLEAN) and "Clean" not in segs:
        segs.append("Clean")
    return segs


def _heading_text(con, doc_id: str, limit: int = 60) -> tuple[list[str], list[str]]:
    """Return (heading_paths flattened, heading + first-body-snippet list) for a doc."""
    rows = con.execute(
        "SELECT heading_path, kind, tokens FROM section WHERE doc_id=? ORDER BY ord LIMIT ?",
        [doc_id, limit]).fetchall()
    heads = []
    snippets = []
    for hp, kind, tok in rows:
        h = " / ".join(hp) if hp else ""
        heads.append(h)
        snippets.append(f"{h} [{kind}:{tok}]")
    return heads, snippets


def build_index() -> Path:
    con = connect()
    try:
        tracked = _tracked_paths()
        # load all non-book docs (batched to keep memory low)
        docs = []
        batch = []
        last = ""
        while True:
            rows = con.execute("""
                SELECT doc_id, path, source_file, publisher_id, doc_type, title,
                       published_at, period_from, period_to, public_ok, frontmatter
                FROM document WHERE path > ? ORDER BY path LIMIT 2000
            """, [last]).fetchall()
            if not rows:
                break
            last = rows[-1][1]
            docs.extend(rows)
            if len(docs) >= 80000:
                break

        pub_docs = defaultdict(list)   # slug -> list[doc dict]
        n_book = 0
        for doc_id, path, source_file, pub, doc_type, title, pub_at, pf, pt, pubok, fm in docs:
            try:
                fmj = json.loads(fm) if fm else {}
            except Exception:
                fmj = {}
            rec = {
                "doc_id": doc_id, "path": path, "source_file": source_file,
                "publisher_id": pub, "doc_type": doc_type, "title": title,
                "published_at": pub_at.isoformat() if pub_at else None,
                "period_from": pf.isoformat() if pf else None,
                "period_to": pt.isoformat() if pt else None,
                "public_ok": bool(pubok),
            }
            if is_book(rec):
                n_book += 1
                continue
            rec["slug"] = _slug(pub)
            rec["series"] = detect_series(path, title, pub, fmj)
            rec["md_link"] = f"{BLOB}{path}" if path in tracked else None
            rec["src_link"] = (f"{BLOB}{source_file}" if source_file and source_file in tracked
                               else None)
            rec["pages"] = int(fmj["pages"]) if str(fmj.get("pages", "")).isdigit() else None
            wc = fmj.get("word_count")
            rec["words"] = int(wc) if str(wc).isdigit() else None
            rec["category"] = fmj.get("category")
            rec["sector"] = fmj.get("sector")
            rec["desk"] = fmj.get("desk")
            rec["vessel_class"] = fmj.get("vessel_class")
            heads, _ = _heading_text(con, doc_id)
            rec["segments"] = segments_from_heading(path, title, fmj, heads)
            pub_docs[rec["slug"]].append(rec)

        # per-publisher: group into series, sort by date
        index_meta = {
            "publishers": {},
            "counts": {},
        }
        total = 0
        series_by_pub = defaultdict(Counter)
        pub_first: dict[str, str] = {}
        pub_last: dict[str, str] = {}
        for slug, recs in pub_docs.items():
            recs.sort(key=lambda r: r["published_at"] or "0000")
            pub = recs[0]["publisher_id"]
            series = defaultdict(list)
            for r in recs:
                series[r["series"]].append(r)
            ser_index = {}
            for sname, srecs in series.items():
                srecs.sort(key=lambda r: r["published_at"] or "0000")
                ser_index[sname] = {
                    "count": len(srecs),
                    "first": srecs[0]["published_at"],
                    "latest": srecs[-1]["published_at"],
                    "issues": [r["published_at"] for r in srecs],
                }
                series_by_pub[slug][sname] = len(srecs)
            total += len(recs)
            dates = [r["published_at"] for r in recs if r["published_at"]]
            index_meta["publishers"][slug] = {
                "name": pub, "doc_count": len(recs), "series": ser_index,
                "first": min(dates) if dates else None,
                "latest": max(dates) if dates else None,
            }
            pub_first[slug] = min(dates) if dates else None
            pub_last[slug] = max(dates) if dates else None

        index_meta["counts"] = {"total_docs": total, "publishers": len(pub_docs),
                                "books_excluded": n_book}

        # write index.json
        LIB_DIR.mkdir(parents=True, exist_ok=True)
        index_path = LIB_DIR / "index.json"
        meta = meta_block(con, source_counts=index_meta["counts"])
        obj = {"meta": meta, **index_meta}
        write_json(index_path, obj)

        # write per-publisher shards (no summaries yet; summaries merged later)
        MAX_SHARD_BYTES = 1_400_000
        for slug, recs in pub_docs.items():
            by_year = defaultdict(list)
            for r in recs:
                yr = (r["published_at"] or "0000")[:4]
                by_year[yr].append(r)
            single = {"meta": {"publisher": slug, "issues": len(recs)}, "issues": recs}
            if len(json.dumps(single, ensure_ascii=False)) > MAX_SHARD_BYTES and len(recs) > 500:
                stale = LIB_DIR / f"{slug}.json"
                if stale.exists():
                    stale.unlink()
                for yr, yrecs in by_year.items():
                    shard = LIB_DIR / f"{slug}_{yr}.json"
                    write_json(shard, {"meta": {"publisher": slug, "year": yr},
                                       "issues": yrecs})
            else:
                shard = LIB_DIR / f"{slug}.json"
                write_json(shard, single)
        print(f"library index: {total} docs, {len(pub_docs)} publishers, "
              f"{n_book} books excluded, {sum(1 for _ in pub_docs)} shards")
        return index_path
    finally:
        con.close()


if __name__ == "__main__":
    build_index()
