#!/usr/bin/env python3
"""
scripts/acquire/sync_hellenic_live.py
High-speed incremental harvester for Hellenic Shipping News intelligence.
Uses the WordPress REST API to detect, catalog, and download new reports:
- Category 123: Weekly Shipbrokers Reports (SSY, Xclusiv, Clarksons, Carriers, ISM, Star Asia, Affinity, etc.)
- Category 132: Weekly Shipbuilding Reports (Clarksons/breakwave re-file their sales & purchases report here
  when it is NOT listed under 123; e.g. weekly-20 / 2026-11-27, post 1157484, was cat 132 only)
- Category 126: Weekly Demolition Reports (GMS, Best Oasis, Athenian)
- Category 119: Chinese Iron Ore & Steelmaking Reports (MMi Daily Reports)
- Categories 162 & 164: Weekly Time Charter Estimates (Alibra Dry & Tankers)
- Category 129: Weekly Vessel Valuations (VesselsValue)
"""

import os
import re
import sys
import json
import time
import urllib.request
import urllib.parse
from datetime import datetime
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pdf_dedup import identical_copy  # noqa: E402  (byte-identical re-post guard)
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
HEADERS = {"User-Agent": USER_AGENT}

BROKER_MANIFEST_CSV = ROOT / "corpus" / "01-brokers" / "shipbrokers_manifest.csv"

BROKER_SLUG_MAP = {
    "affinity": "affinity",
    "banchero": "banchero_costa",
    "bancosta": "banchero_costa",
    "advanced": "advanced_shipping",
    "allied": "allied",
    "intermodal": "intermodal",
    "xclusiv": "xclusiv",
    "gibson": "gibson",
    "clarksons": "clarksons",
    "clarkson": "clarksons",
    "lion": "lion",
    "agora": "agora",
    "carriers": "carriers",
    "optima": "optima",
    "intership": "intership",
    "star asia": "star_asia",
    "asiasis": "star_asia",
    "cotzias": "cotzias",
    "weber": "weberseas",
    "golden destiny": "golden_destiny",
    "anchor": "anchor",
    "alibra": "alibra",
    "fearnleys": "fearnleys",
    "ssy": "ssy",
    "simpson": "ssy",
    "ism": "ism",
}

def detect_broker_slug(title, content):
    t_lower = (title + " " + content[:400]).lower()
    for k, v in BROKER_SLUG_MAP.items():
        if k in t_lower:
            return v
    return "other"

def detect_demolition_slug(title, content):
    t_lower = (title + " " + content[:400]).lower()
    if "gms" in t_lower:
        return "gms"
    elif "best oasis" in t_lower:
        return "best_oasis"
    elif "athenian" in t_lower:
        return "athenian"
    return "other"

def extract_week(title):
    m = re.search(r'(?:week|wk|w)\s*(\d{1,2})', title, re.I)
    return f"W{int(m.group(1)):02d}" if m else "N/A"

def fetch_api_posts(category_id, pages=2, per_page=50):
    posts = []
    for p in range(1, pages + 1):
        url = f"https://www.hellenicshippingnews.com/wp-json/wp/v2/posts?categories={category_id}&per_page={per_page}&page={p}"
        req = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                batch = json.loads(resp.read().decode("utf-8"))
                if not batch:
                    break
                posts.extend(batch)
                time.sleep(0.5)
        except Exception as e:
            print(f"    Notice fetching category {category_id} page {p}: {e}")
            break
    return posts

def _load_untracked_inventory() -> set:
    inv_path = ROOT / "corpus" / "_inventory_untracked.json"
    if not inv_path.exists():
        return set()
    try:
        data = json.loads(inv_path.read_text(encoding="utf-8"))
        items = data.get("entries") or data.get("files") or []
        return {
            str(f.get("path", "")).replace("\\", "/")
            for f in items
            if (f.get("bytes") or f.get("size_bytes") or 0) > 500
        }
    except Exception:
        return set()

UNTRACKED_INVENTORY = _load_untracked_inventory()

def _is_in_inventory(target_path: Path) -> bool:
    try:
        rel = str(target_path.relative_to(ROOT)).replace("\\", "/")
        return rel in UNTRACKED_INVENTORY
    except Exception:
        return False

def download_file(url, target_path):
    """Download url to target_path. Returns (ok, status, resolved_path).

    ok is True only when the file was newly written. status is one of
    downloaded / cached / duplicate / failed. resolved_path is the canonical
    path holding the bytes: target_path for a fresh write, the byte-identical
    twin found by identical_copy for a duplicate, else target_path.
    """
    if (target_path.exists() and target_path.stat().st_size > 1024) or _is_in_inventory(target_path):
        return False, "cached", target_path
    target_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers=HEADERS)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = resp.read()
                if len(data) > 500:
                    if target_path.suffix.lower() == ".pdf":
                        twin = identical_copy(target_path.parent, data)
                        if twin is not None:
                            print(f"  [=] Same bytes already held as {twin.name}; not saving {target_path.name}")
                            return False, "duplicate", twin
                    with open(target_path, "wb") as f:
                        f.write(data)
                    # Dual-save mirror if under corpus/02-hellenic
                    try:
                        rel = target_path.relative_to(ROOT / "corpus" / "02-hellenic")
                        legacy_dest = ROOT / "reports" / "hellenic" / rel
                        legacy_dest.parent.mkdir(parents=True, exist_ok=True)
                        if not legacy_dest.exists():
                            with open(legacy_dest, "wb") as lf:
                                lf.write(data)
                    except Exception:
                        pass
                    return True, "downloaded", target_path
        except Exception as e:
            time.sleep(1.0)
    return False, "failed", target_path

def _backfill_failed(df_man, lookback_days=56):
    """Retry downloads for manifest rows that failed but have a pdf_url.

    Posts fall out of the fetch window (2 pages per category, ~8 weeks) and their
    failed row would otherwise never be retried. This pass walks manifest rows whose
    status is 'failed' with a pdf_url and no file on disk, re-downloads them into the
    canonical corpus path, and updates the row in place.

    Returns (df_man, n_retried, n_still_failed, total_targeted).
    """
    from datetime import datetime, timedelta
    import pandas as pd
    if df_man is None or df_man.empty:
        return df_man, 0, 0, 0
    cutoff = pd.Timestamp.now() - pd.Timedelta(days=lookback_days)
    date_col = pd.to_datetime(df_man["date"], errors="coerce")
    mask = (
        (df_man["download_status"].fillna("") == "failed")
        & df_man["pdf_url"].notna()
        & (df_man["pdf_url"].astype(str).str.len() > 0)
        & date_col.notna()
        & (date_col >= cutoff)
    )
    total = int(mask.sum())
    if total == 0:
        return df_man, 0, 0, 0
    retried = 0
    still_failed = 0
    for idx in df_man.index[mask]:
        row = df_man.loc[idx]
        pdf_url = str(row["pdf_url"])
        title = str(row["title"])
        date_iso = str(row["date"])[:10]
        year = date_iso[:4]
        # Prefer the broker/week the original sync recorded for this post; re-detection
        # from the title alone can misroute posts whose broker only appears in the content.
        broker_slug = str(row.get("broker", "")).strip() if row.get("broker") else ""
        if not broker_slug or broker_slug.lower() in ("other broker", "nan", "none", "other"):
            broker_slug = detect_broker_slug(title, "") or "other"
        week = str(row.get("week", "")).strip() if row.get("week") else ""
        if not week or week == "nan":
            week = extract_week(title)
        raw_fn = urllib.parse.unquote(pdf_url.split("/")[-1])
        sanitized_fn = re.sub(r'[\\/*?:"<>| ]', "_", raw_fn)
        if not sanitized_fn.lower().endswith(".pdf"):
            sanitized_fn += ".pdf"
        wk_str = f"_{week}" if week != "N/A" else ""
        final_name = f"{broker_slug}_{year}{wk_str}_{sanitized_fn}"
        dest = ROOT / "corpus" / "01-brokers" / broker_slug / year / final_name
        dl_ok, dl_status, resolved = download_file(pdf_url, dest)
        # A duplicate twin or an already-cached file still counts as recovered.
        if dl_ok or resolved.exists():
            df_man.at[idx, "local_path"] = str(resolved.relative_to(ROOT)).replace("\\", "/")
            df_man.at[idx, "file_size_bytes"] = resolved.stat().st_size if resolved.exists() else 0
            df_man.at[idx, "download_status"] = "downloaded" if dl_ok else ("cached" if resolved.exists() else dl_status)
            retried += 1
        else:
            still_failed += 1
    return df_man, retried, still_failed, total

def sync_shipbrokers():
    print("\n--- Synchronizing Categories 123 + 132 (Weekly Shipbrokers / Shipbuilding) ---")
    # Category 132 is "Weekly Shipbuilding Reports". Clarksons (and breakwave) re-file
    # their S&P report there when it is NOT listed under 123; clarksons weekly-20
    # (2026-11-27, post 1157484) was cat 132 ONLY, so syncing just 123 missed it.
    # Merge both, dedupe by post_id, then run the normal manifest/download logic.
    posts = fetch_api_posts(123, pages=2, per_page=50)
    posts_132 = fetch_api_posts(132, pages=2, per_page=50)
    seen_ids = {str(p["id"]) for p in posts}
    for p in posts_132:
        if str(p["id"]) not in seen_ids:
            posts.append(p)
            seen_ids.add(str(p["id"]))
    print(f"  Fetched {len(posts)} recent shipbroker posts (cat 123 + 132, deduped)")

    # Load manifest
    manifest_rows = []
    existing_pids = set()
    if BROKER_MANIFEST_CSV.exists():
        df_man = pd.read_csv(BROKER_MANIFEST_CSV, dtype={"post_id": str})
        existing_pids = set(df_man["post_id"].astype(str).tolist())
    else:
        df_man = None

    new_downloads = 0
    new_manifest_records = []

    for p in posts:
        pid = str(p["id"])
        title = p["title"]["rendered"]
        date_iso = p["date"][:10]
        year = date_iso[:4]
        content = p.get("content", {}).get("rendered", "")
        broker_slug = detect_broker_slug(title, content)
        week = extract_week(title)

        pdfs = re.findall(r'https?://[^\s"\'<>]+\.pdf', content, re.I)
        pdf_url = pdfs[0].strip() if pdfs else ""

        local_path = ""
        status = "no_pdf"
        file_size = 0

        if pdf_url:
            raw_fn = urllib.parse.unquote(pdf_url.split("/")[-1])
            sanitized_fn = re.sub(r'[\\/*?:"<>| ]', "_", raw_fn)
            if not sanitized_fn.lower().endswith(".pdf"):
                sanitized_fn += ".pdf"
            wk_str = f"_{week}" if week != "N/A" else ""
            final_name = f"{broker_slug}_{year}{wk_str}_{sanitized_fn}"
            dest = ROOT / "corpus" / "01-brokers" / broker_slug / year / final_name

            dl_ok, dl_status, resolved = download_file(pdf_url, dest)
            if dl_ok:
                new_downloads += 1
                print(f"  [+] Downloaded: {resolved.name} ({resolved.stat().st_size // 1024} KB)")
            local_path = str(resolved.relative_to(ROOT)).replace("\\", "/") if resolved.exists() else ""
            status = "downloaded" if dl_ok else ("cached" if resolved.exists() else "failed")
            file_size = resolved.stat().st_size if resolved.exists() else 0

        if pid not in existing_pids:
            new_manifest_records.append({
                "post_id": pid,
                "title": title,
                "date": date_iso,
                "year": int(year),
                "week": week,
                "broker": broker_slug,
                "post_url": p.get("link", ""),
                "pdf_url": pdf_url,
                "has_pdf": bool(pdf_url),
                "local_path": local_path,
                "file_size_bytes": file_size,
                "download_status": status,
            })
            existing_pids.add(pid)

    # 8-week catch-up: retry failed-with-pdf rows that fell out of the fetch window.
    n_retried = n_still = n_target = 0
    if df_man is not None:
        df_man, n_retried, n_still, n_target = _backfill_failed(df_man)

    if new_manifest_records:
        df_new = pd.DataFrame(new_manifest_records)
        if df_man is not None:
            df_man = pd.concat([df_man, df_new], ignore_index=True).drop_duplicates(subset=["post_id"])
            df_man.sort_values(by="date", ascending=False, inplace=True)
        else:
            df_man = df_new.sort_values(by="date", ascending=False)
    if df_man is not None:
        df_man.to_csv(BROKER_MANIFEST_CSV, index=False, lineterminator="\n")
        print(f"  Manifest written: {len(df_man)} rows "
              f"(+{len(new_manifest_records)} new, backfill retried {n_retried}/{n_target}, still failed {n_still})")
    else:
        print("  Shipbrokers manifest is empty (nothing fetched).")

    print(f"  New PDFs downloaded: {new_downloads}")
    return new_downloads

def sync_demolition():
    print("\n--- Synchronizing Category 126 (Weekly Demolition) ---")
    posts = fetch_api_posts(126, pages=1, per_page=30)
    print(f"  Fetched {len(posts)} recent demolition posts from API")
    new_dl = 0
    
    for p in posts:
        pid = str(p["id"])
        title = p["title"]["rendered"]
        date_iso = p["date"][:10]
        year = date_iso[:4]
        content = p.get("content", {}).get("rendered", "")
        slug = detect_demolition_slug(title, content)
        if slug == "other":
            continue
            
        pdfs = re.findall(r'https?://[^\s"\'<>]+\.pdf', content, re.I)
        if not pdfs:
            continue
            
        pdf_url = pdfs[0].strip()
        raw_fn = urllib.parse.unquote(pdf_url.split("/")[-1])
        sanitized_fn = re.sub(r'[\\/*?:"<>| ]', '_', raw_fn)
        clean_title_slug = re.sub(r'[^a-zA-Z0-9]+', '-', title).strip('-').lower()[:40]
        dest_name = f"{date_iso}_{clean_title_slug}_{sanitized_fn}"
        dest = ROOT / "corpus" / "02-hellenic" / "demolition" / "pdfs" / slug / dest_name
        
        ok, st, resolved = download_file(pdf_url, dest)
        if ok:
            new_dl += 1
            print(f"  [+] Downloaded: {slug}/{resolved.name} ({resolved.stat().st_size // 1024} KB)")
            
    print(f"  New demolition PDFs downloaded: {new_dl}")
    return new_dl

def sync_iron_ore():
    print("\n--- Synchronizing Category 119 (Chinese Iron Ore & Steelmaking) ---")
    posts = fetch_api_posts(119, pages=1, per_page=30)
    print(f"  Fetched {len(posts)} recent iron ore posts from API")
    new_dl = 0
    
    for p in posts:
        pid = str(p["id"])
        title = p["title"]["rendered"]
        date_iso = p["date"][:10]
        year = date_iso[:4]
        content = p.get("content", {}).get("rendered", "")
        
        pdfs = re.findall(r'https?://[^\s"\'<>]+\.pdf', content, re.I)
        if not pdfs:
            continue
            
        pdf_url = pdfs[0].strip()
        raw_fn = urllib.parse.unquote(pdf_url.split("/")[-1])
        sanitized_fn = re.sub(r'[\\/*?:"<>| ]', '_', raw_fn)
        clean_title_slug = re.sub(r'[^a-zA-Z0-9]+', '-', title).strip('-').lower()[:40]
        dest_name = f"{date_iso}_{clean_title_slug}_{sanitized_fn}"
        dest = ROOT / "corpus" / "02-hellenic" / "iron_ore" / "pdfs" / year / dest_name
        
        ok, st, resolved = download_file(pdf_url, dest)
        if ok:
            new_dl += 1
            print(f"  [+] Downloaded: iron_ore/{year}/{resolved.name} ({resolved.stat().st_size // 1024} KB)")
            
    print(f"  New iron ore PDFs downloaded: {new_dl}")
    return new_dl

UPLOAD_IMG_RE = re.compile(r'<img[^>]*?\ssrc="(https://www\.hellenicshippingnews\.com/wp-content/uploads/[^"]+?\.(?:jpe?g|png))"', re.I)


def mirror_article_images(html_path, content):
    """Keep a local copy of every uploaded image of an API-saved article (the VV matrix is one) as
    assets/<html stem>_<image name>; the HTML keeps its remote src and the parsers map it to the copy.
    Runs for already-saved articles too, so an image whose download failed is retried on the next sync."""
    assets = html_path.parent / "assets"
    for url in dict.fromkeys(UPLOAD_IMG_RE.findall(content)):
        name = urllib.parse.unquote(url.rsplit("/", 1)[-1])
        stem, ext = os.path.splitext(name)
        if assets.exists() and any(assets.glob(f"{html_path.stem}_{stem}*{ext}")):
            continue
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=30) as resp:
                data = resp.read()
            # a challenge / error page served under the image URL is not an image: never saved
            ok = data[:3] == b"\xff\xd8\xff" or data[:4] == b"\x89PNG"
            why = "downloaded" if ok else "not an image payload"
        except Exception as e:
            ok, why = False, f"failed ({e})"
        if ok:
            assets.mkdir(parents=True, exist_ok=True)
            (assets / f"{html_path.stem}_{name}").write_bytes(data)
        print(f"  [{'+' if ok else '!'}] Image {name} for {html_path.name}: {why}")


def sync_html_articles():
    print("\n--- Synchronizing Categories 162, 164, 129 (Alibra & VesselsValue HTML) ---")
    categories = [
        (162, "dry_charter"),
        (164, "tanker_charter"),
        (129, "vessel_valuations")
    ]
    new_articles = 0
    for cat_id, cat_slug in categories:
        posts = fetch_api_posts(cat_id, pages=1, per_page=15)
        for p in posts:
            title = p["title"]["rendered"]
            date_iso = p["date"][:10]
            year = date_iso[:4]
            if not re.match(r"^20\d{2}-\d{2}-\d{2}$", date_iso):
                continue
            slug = p.get("slug") or re.sub(r'[^a-zA-Z0-9]+', '-', title).strip('-').lower()
            content = p.get("content", {}).get("rendered", "")
            if len(content.strip()) < 80 or any(err in content for err in ("Error code 520", "Cloudflare Ray ID", "This site can't be reached", "This site can\u2019t be reached")):
                continue
            
            dest = ROOT / "corpus" / "02-hellenic" / cat_slug / year / f"{date_iso}_{slug}.html"
            if not dest.exists() and not _is_in_inventory(dest):
                dest.parent.mkdir(parents=True, exist_ok=True)
                with open(dest, "w", encoding="utf-8", newline="\n") as f:
                    f.write(f"<!-- Title: {title} | Date: {date_iso} | URL: {p.get('link', '')} -->\n")
                    f.write(content)
                new_articles += 1
                print(f"  [+] Saved HTML: {cat_slug}/{year}/{dest.name}")
            if dest.exists():
                mirror_article_images(dest, content)
    print(f"  New HTML articles saved: {new_articles}")
    return new_articles

def main():
    print("=================================================================")
    print("  HELLENIC SHIPPING NEWS LIVE INCREMENTAL HARVESTER              ")
    print("=================================================================")
    t0 = time.time()
    
    n_sb = sync_shipbrokers()
    n_demo = sync_demolition()
    n_io = sync_iron_ore()
    n_html = sync_html_articles()
    
    elapsed = time.time() - t0
    print("\n=================================================================")
    print(f"  Harvest complete in {elapsed:.1f}s.")
    print(f"  Deltas -> Shipbroker PDFs: +{n_sb} | Demo PDFs: +{n_demo} | Iron Ore PDFs: +{n_io} | HTML Articles: +{n_html}")
    print("=================================================================")

if __name__ == "__main__":
    main()
