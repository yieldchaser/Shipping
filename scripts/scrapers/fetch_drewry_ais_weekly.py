"""
fetch_drewry_ais_weekly.py
Automated weekly scraper for Drewry AIS Fleet Analytics PDFs.

How Drewry publishes (verified 2026-12-08):
- The hub page https://www.drewry.co.uk/maritime-research/maritime-research-related-content/ais-weekly-assessment
  carries the headline "AIS Analytics - Week NN YYYY". Its download link needs a free login, but the
  PDFs themselves are public files in Drewry's asset store:
      <host>/AcuCustom/Sitename/DAM/<dam:03d>/Drewry_AIS_<Class>_Week<NN>_<YYYY>.pdf
  served by www.drewry.co.uk and by its CloudFront origin d3oqpwy03c1jnz.cloudfront.net.
  A missing file returns 403 on CloudFront.
- Each issue carries three of the ten classes (one crude, one dry bulk, one product or LPG), rotating.
- DAM is an upload folder number that steps up every few months (034 for W39, 035 for W45 and W49).
- Issues are not strictly weekly: W44 and W46-W48 of 2026 were never published (the hub went from
  Week 45 on 12 Nov straight to Week 49 on 8 Dec).

Each run:
- reads the hub headline (one request) to learn the latest published week;
- probes every class for each week from the newest catalogued one up to the current ISO week
  (crossing year ends), over DAM folders last_dam..last_dam+spread, CloudFront first;
- downloads new PDFs to corpus/06-drewry/ais and appends reports/drewry/ais_manifest.csv;
- reports status-code counts, so "not published yet" (all 403/404) is distinguishable from
  "blocked" (429 / errors), and warns when the hub shows a newer week than any file found
  (meaning the filename or folder pattern changed).
Idempotent: skips files already in the manifest.
"""

import argparse
import csv
import hashlib
import json
import re
import sys
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import requests

# scripts/ holds source_archive_utils_v2; CI runs this file directly, so it is not on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source_archive_utils_v2 import drewry_ais_root  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PDF_DIR = drewry_ais_root()
MANIFEST_FILE = REPO_ROOT / "reports" / "drewry" / "ais_manifest.csv"
CHECKPOINT_FILE = REPO_ROOT / "data" / "derived" / "drewry_ais_checkpoint.json"

# CloudFront first: www.drewry.co.uk rate-limits (429) bursts of requests.
HOSTS = ["https://d3oqpwy03c1jnz.cloudfront.net", "https://www.drewry.co.uk"]
DAM_PATH = "/AcuCustom/Sitename/DAM"
HUB_URL = "https://www.drewry.co.uk/maritime-research/maritime-research-related-content/ais-weekly-assessment"
PAUSE_S = 0.3

VESSEL_CLASSES = [
    "Crude_Suezmax", "Crude_VLCC", "Crude_Aframax",
    "Drybulk_Panamax", "Drybulk_Capesize", "Drybulk_Supramax", "Drybulk_Handysize",
    "Product_LR2", "Product_LR1",
    "LPG_FR",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def load_manifest():
    """Load existing filenames from manifest."""
    seen = set()
    if MANIFEST_FILE.exists():
        with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("filename"):
                    seen.add(row["filename"])
    return seen


def load_checkpoint():
    """Load latest anchor DAM ID."""
    if CHECKPOINT_FILE.exists():
        try:
            with open(CHECKPOINT_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"last_dam_id": 35, "last_week": 49, "last_year": 2026}


def save_checkpoint(data):
    """Persist latest anchor DAM ID."""
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(CHECKPOINT_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2)


def append_to_manifest(entries):
    """Append newly discovered rows to ais_manifest.csv."""
    if not entries:
        return
    MANIFEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    file_exists = MANIFEST_FILE.exists()
    with open(MANIFEST_FILE, "a", newline="", encoding="utf-8") as f:
        fieldnames = ["filename", "year", "week", "vessel_class", "size_bytes", "sha256"]
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        if not file_exists:
            writer.writeheader()
        for entry in entries:
            writer.writerow(entry)


def newest_catalogued(known_files):
    """(year, week) of the newest report in the manifest, or None."""
    yw = [(int(m.group(2)), int(m.group(1))) for f in known_files
          if (m := re.search(r"_Week(\d+)_(\d{4})", f))]
    return max(yw) if yw else None


def weeks_between(start_yw, end_date):
    """ISO (year, week) pairs from start_yw (inclusive) through end_date's ISO week, crossing year ends."""
    y, w = start_yw
    d = date.fromisocalendar(y, w, 1)
    out = []
    while d <= end_date:
        iy, iw, _ = d.isocalendar()
        out.append((iy, iw))
        d += timedelta(days=7)
    return out


def hub_latest_week():
    """(year, week) from the hub headline 'AIS Analytics - Week NN YYYY', or None if unreadable."""
    try:
        r = requests.get(HUB_URL, headers=HEADERS, timeout=30)
    except requests.exceptions.RequestException as e:
        print(f"  hub page unreachable: {e}", flush=True)
        return None
    if r.status_code != 200:
        print(f"  hub page HTTP {r.status_code}", flush=True)
        return None
    m = re.search(r"AIS Analytics\s*-\s*Week\s*(\d{1,2})\s*(\d{4})", r.text)
    return (int(m.group(2)), int(m.group(1))) if m else None


def probe_url(filename, dam_id, codes):
    """First host that serves the PDF, else None. Tallies status codes per host."""
    for host in HOSTS:
        url = f"{host}{DAM_PATH}/{dam_id:03d}/{filename}"
        try:
            r = requests.head(url, headers=HEADERS, timeout=10, allow_redirects=True)
            status = r.status_code
            ctype = r.headers.get("Content-Type", "").lower()
        except requests.exceptions.RequestException:
            status, ctype = "error", ""
        codes[(host.split("//")[1].split(".")[0], status)] += 1
        time.sleep(PAUSE_S)
        if status == 200 and "pdf" in ctype:
            return url
        if status in (403, 404):
            # a clean "not there" on CloudFront is authoritative; don't spend a request on drewry.co.uk
            return None
    return None


def fetch_pdf(url, filename, year, week, cls, dry_run):
    resp = requests.get(url, headers=HEADERS, timeout=60)
    content = resp.content
    if resp.status_code != 200 or len(content) < 1000 or not content.startswith(b"%PDF"):
        print(f"  [SKIP] {url} -> HTTP {resp.status_code}, {len(content)} bytes, not a PDF", flush=True)
        return None
    print(f"  [FOUND] {url} ({len(content):,} bytes)", flush=True)
    if dry_run:
        return None
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    (PDF_DIR / filename).write_bytes(content)
    return {"filename": filename, "year": year, "week": week, "vessel_class": cls,
            "size_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def run_weekly(lookback_weeks: int = 1, spread: int = 2, dry_run: bool = False):
    today = date.today()
    iso_year, iso_week, _ = today.isocalendar()
    print(f"=== Drewry AIS Weekly Ingest: {iso_year}-W{iso_week:02d} ===", flush=True)

    known_files = load_manifest()
    checkpoint = load_checkpoint()
    last_dam = int(checkpoint.get("last_dam_id", 35))
    newest = newest_catalogued(known_files)

    # From the newest catalogued week (so a long pause is always covered), but at least lookback weeks.
    back = today - timedelta(weeks=lookback_weeks)
    start = min(newest, back.isocalendar()[:2]) if newest else back.isocalendar()[:2]
    weeks = weeks_between(start, today)
    dams = list(range(max(1, last_dam), last_dam + spread + 1))

    hub = hub_latest_week()
    print(f"Hub headline: {'Week %02d %d' % (hub[1], hub[0]) if hub else 'unreadable'}; "
          f"newest catalogued: {'W%02d %d' % (newest[1], newest[0]) if newest else 'none'}", flush=True)
    print(f"Checking {len(weeks)} weeks {weeks[0]}..{weeks[-1]} across DAM/{dams[0]:03d}-{dams[-1]:03d}", flush=True)

    codes = Counter()
    new_downloads = []
    latest_hit_dam = last_dam
    for year, week in weeks:
        for cls in VESSEL_CLASSES:
            filename = f"Drewry_AIS_{cls}_Week{week:02d}_{year}.pdf"
            if filename in known_files:
                continue
            for dam_id in dams:
                url = probe_url(filename, dam_id, codes)
                if not url:
                    continue
                entry = fetch_pdf(url, filename, year, week, cls, dry_run)
                if entry:
                    new_downloads.append(entry)
                    known_files.add(filename)
                latest_hit_dam = max(latest_hit_dam, dam_id)
                break

    print("Probe status counts: " + ", ".join(f"{h}:{s}={n}" for (h, s), n in sorted(codes.items(), key=str)), flush=True)
    clean_misses = sum(n for (h, s), n in codes.items() if s in (403, 404))
    blocked = sum(n for (h, s), n in codes.items() if s == 429 or s == "error")
    if blocked and blocked >= clean_misses:
        print(f"::warning title=Drewry AIS probe blocked::{blocked} probes got 429/errors vs {clean_misses} clean misses; "
              "results this run say nothing about publication.", flush=True)

    if dry_run:
        print(f"[DRY RUN] Finished probe. Detected {len(new_downloads)} new files.", flush=True)
        return

    if new_downloads:
        append_to_manifest(new_downloads)
        print(f"Downloaded and cataloged {len(new_downloads)} new AIS report(s).", flush=True)
        newest = newest_catalogued(known_files)
        checkpoint.update({"last_dam_id": latest_hit_dam, "last_week": newest[1], "last_year": newest[0]})
        save_checkpoint(checkpoint)
    else:
        print("No new AIS reports found this cycle.", flush=True)

    newest = newest_catalogued(known_files)
    if hub and newest and hub > newest:
        print(f"::warning title=Drewry AIS pattern changed?::Hub shows Week {hub[1]} {hub[0]} but no file for it "
              f"was found (newest catalogued W{newest[1]:02d} {newest[0]}). Check the DAM folder and filename "
              "on the hub's download link.", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Drewry AIS Weekly Reports Scraper")
    parser.add_argument("--lookback", type=int, default=1, help="Minimum weeks to look back (default: 1)")
    parser.add_argument("--spread", type=int, default=2, help="DAM ID search spread (default: 2)")
    parser.add_argument("--dry-run", action="store_true", help="Probe without writing to disk")
    args = parser.parse_args()
    run_weekly(lookback_weeks=args.lookback, spread=args.spread, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
