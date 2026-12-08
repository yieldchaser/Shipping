"""Library & digest: normalised publisher directory, per-publisher issue
lists (lazy files) and the 14-day digest.

Fixes: summaries were objects rendered as "[object Object]"; raw PDF slugs
used as titles; Fearnleys and "Fearnleys PDF" listed as two brokers; the
20,948 vs 20,960 count gap (12 reference books are excluded from the public
library and are now disclosed).
"""
from __future__ import annotations

import json
import re
import subprocess
from collections import defaultdict
from pathlib import Path

import pandas as pd

from scripts.intel.common import SITE, TIER, TIER_LABEL, dmy, write_json

LIB = SITE / "library"
OUT_DIR = "library_pub"

PUB_NAME = {
    "advanced_shipping": "Advanced Shipping", "affinity": "Affinity", "agora": "Agora",
    "alibra": "Alibra", "athenian": "Athenian", "baltic": "Baltic Exchange", "banchero": "Banchero Costa",
    "best_oasis": "Best Oasis", "breakwave": "Breakwave", "clarksons": "Clarksons", "drewry": "Drewry",
    "fearnleys": "Fearnleys", "gibson": "Gibson", "gms": "GMS", "intermodal": "Intermodal",
    "ism": "ISM Coasters & Mini-Bulkers", "lion": "Lion", "mmi": "MMI", "poten": "Poten",
    "seabrokers": "Seabrokers", "seasure": "Seasure", "signal": "Signal", "smm": "Shanghai Metals Market",
    "ssy": "SSY", "star_asia": "Star Asia", "vesselsvalue": "VesselsValue", "xclusiv": "Xclusiv",
}
COMPANIES = {"ardmore", "castor", "dht", "diana", "okeanis", "eurodry", "frontline", "globus", "genco",
             "golden_ocean", "insw", "dorian", "nat", "navigator", "safe_bulkers", "star_bulk", "sfl",
             "seanergy", "scorpio", "teekay", "ten", "torm"}
COMMODITY = {"bhp", "rio_tinto", "vale", "smm"}
AGGREGATED = {"vesselsvalue"}  # reached the corpus via Hellenic Shipping News reprints


def _tier(slug: str, name: str) -> tuple[int, str]:
    if slug in COMPANIES:
        return 5, "Company filing"
    if slug in COMMODITY:
        return 6, "Commodity / miner"
    if slug in AGGREGATED:
        return 4, TIER_LABEL[4]
    t = TIER.get(name, 3 if slug in ("agora", "alibra", "mmi", "seasure", "ism") else 4)
    return t, TIER_LABEL.get(t, "Other")


_LONGDATE = re.compile(r"\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})\b", re.I)
_SLUGLIKE = re.compile(r"^[a-z0-9_\-\.]+$")


def clean_title(title: str, series: str | None, pub: str, date: str) -> str:
    t = (title or "").strip()
    if not t or _SLUGLIKE.match(t) or t.lower().endswith((".pdf", ".md")):
        base = series or pub
        return f"{base} — {dmy(date)}"
    t = re.sub(r"\s+-\s+", " — ", t)
    t = _LONGDATE.sub(lambda m: f"{int(m.group(1))} {m.group(2)[:3].title()} {m.group(3)}", t)
    return t


_CJK = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def _foreign(t) -> bool:
    """The KB summariser occasionally answers in Chinese (23 issues by 2026-12)."""
    return bool(t) and len(_CJK.findall(json.dumps(t, ensure_ascii=False))) > 5


def _summary(x) -> dict:
    s = x.get("summary")
    if _foreign(s):
        return {"text": None, "points": [], "numbers": [], "flag": None}
    if isinstance(s, str):
        return {"text": s.strip() or None, "points": [], "numbers": [], "flag": None}
    if not isinstance(s, dict):
        return {"text": None, "points": [], "numbers": [], "flag": None}
    pts = []
    for c in s.get("market_calls") or []:
        if isinstance(c, str):
            pts.append(c.strip())
        elif isinstance(c, dict):
            txt = c.get("call") or c.get("text") or c.get("quote") or ""
            seg = c.get("segment")
            d = c.get("direction")
            if txt:
                pts.append((f"{seg}: " if seg else "") + str(txt).strip() + (f" ({d})" if d else ""))
    nums = []
    for k in s.get("key_numbers") or []:
        if isinstance(k, dict) and k.get("quote"):
            nums.append(str(k["quote"]).strip())
        elif isinstance(k, str):
            nums.append(k.strip())
    flag = s.get("flag")
    return {"text": (s.get("summary") or None), "points": pts[:5], "numbers": nums[:4],
            "flag": flag if isinstance(flag, str) and flag.strip() else None,
            "auto": s.get("method") == "extractive"}


GH = "https://github.com/yieldchaser/Shipping/blob/main/"


_TRACKED: set[str] | None = None


def _tracked() -> set[str]:
    """Repo paths under version control: links to anything else would 404 on GitHub."""
    global _TRACKED
    if _TRACKED is None:
        try:
            out = subprocess.run(["git", "ls-files", "corpus", "data/extracted/md"], capture_output=True,
                                 text=True, encoding="utf-8", cwd=SITE.parent.parent, check=True).stdout
            _TRACKED = set(out.splitlines())
        except Exception:
            _TRACKED = set()
    return _TRACKED


def _rel(u):
    if not u:
        return None
    p = u[len(GH):] if u.startswith(GH) else u
    tr = _tracked()
    return p if (not tr or p in tr) else None


_FM = re.compile(r"\A---\n(.*?)\n---\n", re.S)
_META = re.compile(r"(Contact\s*:|For more information|Original URL|Source Document|Record ID|Assessment Dates|Publication Date|Issue Date|Report Week|Publisher\s*:|Category\s*:|^\s*-?\s*(Date|Source|Sector|Desk|Comment Type|Index Definition)\s*:)", re.I)
_FILING = re.compile(r"SECURITIES EXCHANGE ACT|Registrant|FORM (10-K|10-Q|8-K|20-F|6-K)", re.I)
_KV = re.compile(r"^-\s*[^:]{1,60}:\s")
_SKIP = re.compile(r"^\s*(#|\||!\[|<|>|\*\*?(source|disclaimer|chart|figure|table)|(source|disclaimer|figure|chart|table)\b|[-=*_]{3,}\s*$)", re.I)


def _lead(md_rel: str | None, limit: int = 360) -> str | None:
    """Subtitle + opening sentences of a parsed report, for issues with no summary.

    Taken verbatim from the issue's own public MD (no model, no paraphrase); the
    site labels it "Opening lines", never "summary".
    """
    if not md_rel:
        return None
    path = SITE.parent.parent / md_rel
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read(20000).replace("\r\n", "\n")   # the opening is all we need
    except OSError:
        return None
    sub = None
    m = _FM.match(raw)
    if m:
        sm = re.search(r'^subtitle:\s*"?(.*?)"?\s*$', m.group(1), re.M)
        sub = sm.group(1).strip() if sm and sm.group(1).strip() else None
        raw = raw[m.end():]
    if _FILING.search(raw[:4000]):
        return None   # SEC filings: the opening is legal boilerplate, not a view
    paras = []
    for para in re.split(r"\n\s*\n", raw):
        # Drop parser metadata lines ("Date: ...", "- Source: ...", "Record ID: ...")
        # and bullet "Key: value" stat lines; keep running prose only.
        lines = [re.sub(r"[*_`]{1,3}", "", l).strip() for l in para.strip().splitlines()]
        lines = [l for l in lines if l and not _META.search(l) and not _KV.match(l)]
        t = " ".join(lines)
        if not t or _SKIP.match(t) or len(t) < 60 or t.count("|") > 2:
            continue
        t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)        # links -> text
        t = re.sub(r"[*_`]{1,3}", "", t).strip()
        t = re.sub(r"^By\s?[A-Z][\w'.-]+(?: [A-Z][\w'.-]+){0,2}\s+(?=[A-ZΙ])", "", t)   # byline
        if sub and t.lower().startswith(sub.lower()):
            continue
        paras.append(t)
        if sum(len(x) for x in paras) >= limit:
            break
    body = " ".join(paras)
    if len(body) > limit:
        cut = body[:limit]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        body = cut[:end + 1] if end > limit * 0.4 else cut.rsplit(" ", 1)[0] + " ..."
    out = " - ".join(x for x in (sub, body) if x)
    return out or None


# Feeds that stopped for a known reason: shown as "Ended", not "Stale".
ENDED = {
    "mmi": "Replaced by Shanghai Metals Market (SMM) daily from Sep 2026",
    "golden_ocean": "Merged into CMB.Tech in 2025; no further filings",
}


def build() -> dict:
    idx = json.load(open(LIB / "index.json", encoding="utf-8"))
    now = json.load(open(LIB / "now.json", encoding="utf-8"))
    files = defaultdict(list)
    for p in LIB.glob("*.json"):
        if p.name in ("index.json", "now.json"):
            continue
        slug = re.sub(r"_\d{4}$", "", p.stem)
        files[slug].append(p)
    pubs = []
    total = 0
    for slug, meta in idx["publishers"].items():
        name = PUB_NAME.get(slug) or meta.get("name") or slug
        tier, tier_label = _tier(slug, name)
        issues = []
        for f in files.get(slug, []):
            d = json.load(open(f, encoding="utf-8"))
            for x in d.get("issues", []):
                date = x.get("published_at")
                if not date:
                    continue
                sm = _summary(x)
                md_rel = _rel(x.get("md_link")) if x.get("public_ok", True) else None
                issues.append({
                    "date": date, "title": clean_title(None if _foreign(x.get("title")) else x.get("title"), x.get("series"), name, date),
                    "series": x.get("series"), "summary": sm["text"], "points": sm["points"],
                    "numbers": sm["numbers"], "flag": sm["flag"], "auto": sm.get("auto") or None,
                    "segments": [s for s in (x.get("segments") or []) if isinstance(s, str)][:6],
                    "md": md_rel,
                    "pdf": _rel(x.get("src_link")),
                    "lead": None if (sm["text"] or sm["points"]) else _lead(md_rel),
                })
        # de-duplicate identical (date, title); keep the copy that carries a summary
        seen, uniq = set(), []
        for it in sorted(issues, key=lambda i: (i["date"], bool(i["summary"] or i["points"])), reverse=True):
            k = (it["date"], it["title"].lower())
            if k in seen:
                continue
            seen.add(k)
            uniq.append(it)
        total += len(uniq)
        dates = pd.to_datetime([i["date"] for i in uniq]) if uniq else pd.DatetimeIndex([])
        cad = None
        if len(dates) >= 6:
            gaps = pd.Series(dates.sort_values()).diff().dt.days.dropna().iloc[-26:]
            med = float(gaps.median())
            cad = "daily" if med <= 2 else "weekly" if med <= 9 else "fortnightly" if med <= 18 else "monthly" if med <= 45 else "quarterly" if med <= 120 else "annual"
            cad_days = med
        else:
            cad_days = None
        latest = uniq[0]["date"] if uniq else meta.get("latest")
        stale = None
        if cad_days and latest:
            age = (pd.Timestamp(now["now"]) - pd.Timestamp(latest)).days
            stale = "stale" if age > max(3 * cad_days, 21) else ("late" if age > 2 * cad_days + 3 else None)
        if slug in ENDED:
            stale = "ended"
        out_slug = slug
        write_json(f"{OUT_DIR}/{out_slug}.json", {"publisher": name, "issues": uniq})
        pubs.append({"slug": out_slug, "name": name, "tier": tier, "tier_label": tier_label,
                     "issues": len(uniq), "summarised": sum(1 for i in uniq if i["summary"] or i["points"]),
                     "first": uniq[-1]["date"] if uniq else meta.get("first"), "latest": latest,
                     "cadence": cad, "freshness": stale, "ended_note": ENDED.get(slug),
                     "series": sorted((meta.get("series") or {}).keys())[:8]})
    pubs.sort(key=lambda p: (p["tier"], p["name"]))

    # ---- 14-day digest -----------------------------------------------------
    digest = []
    for f in now.get("flags", []):
        slug = None
        pubname = f.get("publisher") or ""
        for s, n in PUB_NAME.items():
            if pubname.lower().startswith(n.lower().split()[0]):
                slug = s
                break
        digest.append({"date": f.get("date"), "publisher": PUB_NAME.get(slug, pubname.split(" (")[0]),
                       "series": f.get("series"), "headline": f.get("flag"), "summary": f.get("summary")})
    digest.sort(key=lambda d: d["date"] or "", reverse=True)
    shifts = [{"segment": s["segment"], "from": s["from"], "to": s["to"]}
              for s in (now.get("changes") or {}).get("direction_shifts", []) if s.get("segment") != "Other"]
    cov = now.get("coverage", {})
    counts = idx.get("counts", {})
    return {
        "kb_through": now.get("kb_through"),
        "totals": {"reports": sum(p["issues"] for p in pubs), "files": counts.get("total_docs"),
                   "publishers": len(pubs),
                   "reference_books_excluded": counts.get("books_excluded"),
                   # counted from the issues themselves: now.json's count is only refreshed by a full KB run
                   "summarised": sum(p["summarised"] for p in pubs)},
        "digest": {"window_start": cov.get("window_start"), "window_end": cov.get("window_end"),
                   "reports": cov.get("docs_in_window"), "summarised": cov.get("summarized_in_window"),
                   "prev_reports": cov.get("docs_prev_window"), "items": digest[:40],
                   "direction_shifts": shifts},
        "publishers": pubs,
        "link_base": GH,
    }
