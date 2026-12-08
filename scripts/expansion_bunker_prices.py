#!/usr/bin/env python3
"""
Ship & Bunker Fuel Price Collector
==================================
Daily global-average and key-port bunker prices (VLSFO, MGO, IFS380) from
shipandbunker.com into data/bunkers/bunker_prices_daily.csv.

Schema:
    date,port,fuel_grade,price_usd_mt

Each free series (8 ports, 3 regional and 3 global averages) also has its own
page with a `const PORT_CHART = {...}` blob: the full daily history, dated by
the site. Every run re-reads the last HEAL_DAYS days of it, so a missed run
(laptop off, CI outage, a parser break like 10-27..12-03) heals itself, and
chart values win over table values for the same key.

    python scripts/expansion_bunker_prices.py                       # daily
    python scripts/expansion_bunker_prices.py --rewrite-since 2026-08-22

--rewrite-since replaces every row of the chart-backed series from that date
with the chart's. Rows before 2026-10-27 were stamped with the run date (the
job runs just after midnight), one business day late, plus weekend copies of
Friday; the chart and the RPC archive agree on the real dates (490/490).
Graceful failure on layout changes / blocks with a stderr summary.
"""

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime

import requests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_PATH = os.path.join(REPO_ROOT, 'data', 'bunkers', 'bunker_prices_daily.csv')

FIELDNAMES = ['date', 'port', 'fuel_grade', 'price_usd_mt']

BROWSER_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml',
}

# The prices overview page renders one table per region block with the grades
# as COLUMNS (Port | VLSFO | HSFO | MGO | date). The old jQuery-tab layout
# (div#_VLSFO panels, one table per grade) is gone, which is why the parser
# silently matched nothing from 2026-10-27 on. The page-level chart blob still
# carries the three global composites (Global Average / Global 20 Ports /
# Global 4 Ports) that the region tables do not show.
PAGES = [
    ('global_average', 'https://shipandbunker.com/prices'),
]

RETRIES = 3
TIMEOUT = 30
HEAL_DAYS = 30
PAGE_PAUSE_S = 1.5   # be polite: 14 small page loads, one after another

# CSV slug -> page carrying that series' PORT_CHART (paths from the site's own
# PORTS_DATA list). Paywalled ports have no PORT_CHART; these 18 are free.
CHART_PAGES = {
    'singapore': '/prices/apac/sea/sg-sin-singapore',
    'hong_kong': '/prices/apac/ea/cn-hok-hong-kong',
    'rotterdam': '/prices/emea/nwe/nl-rtm-rotterdam',
    'antwerp': '/prices/emea/nwe/be-anr-antwerp',
    'fujairah': '/prices/emea/me/ae-fjr-fujairah',
    'gibraltar': '/prices/emea/med/gi-gib-gibraltar',
    'istanbul': '/prices/emea/med/tr-ist-istanbul',
    'piraeus': '/prices/emea/med/gr-pir-piraeus',
    'houston': '/prices/am/usgac/us-hou-houston',
    'new_york': '/prices/am/namatl/us-nyc-new-york',
    'la_/_long_beach': '/prices/am/nampac/us-lax-la-long-beach',
    'santos': '/prices/am/samatl/br-ssz-santos',
    'americas_average': '/prices/port/AV-AM',
    'apac_average': '/prices/port/AV-APA',
    'emea_average': '/prices/port/AV-EME',
    'global_average_bunker_price': '/prices/port/AV-GLB',
    'global_20_ports_average': '/prices/port/AV-G20',
    'global_4_ports_average': '/prices/port/AV-G04',
}
SITE = 'https://shipandbunker.com'


# Column-grade -> CSV grade. The site calls HSFO "HSFO"; the CSV has always
# used IFO380 for it (IFO380 is the benchmark grade for high-sulphur fuel).
COLUMN_GRADES = (('VLSFO', 'VLSFO'), ('HSFO', 'IFO380'), ('MGO', 'MGO'))

PORT_NAME_MAP = {
    'apac_average': 'apac_average',
    'emea_average': 'emea_average',
    'americas_average': 'americas_average',
    'singapore': 'singapore',
    'hong_kong': 'hong_kong',
    'rotterdam': 'rotterdam',
    'antwerp': 'antwerp',
    'fujairah': 'fujairah',
    'gibraltar': 'gibraltar',
    'istanbul': 'istanbul',
    'piraeus': 'piraeus',
    'houston': 'houston',
    'new_york': 'new_york',
    'la_/_long_beach': 'la_/_long_beach',
    'santos': 'santos',
}


def fetch_with_retry(url):
    for attempt in range(1, RETRIES + 1):
        try:
            r = requests.get(url, headers=BROWSER_HEADERS, timeout=TIMEOUT)
            if r.status_code == 200:
                return r
            print(f"[warn] HTTP {r.status_code} for {url[:80]} (attempt {attempt}/{RETRIES})", file=sys.stderr)
        except requests.RequestException as e:
            print(f"[warn] {e} (attempt {attempt}/{RETRIES})", file=sys.stderr)
        time.sleep(2 ** attempt)
    return None


def parse_price_cell(cell_text):
    m = re.search(r'([\d,]+(?:\.\d+)?)', cell_text or '')
    if not m:
        return None
    try:
        return float(m.group(1).replace(',', ''))
    except ValueError:
        return None


def _row_date(cells, header_date_idx):
    """Parse a row's quote date. The cell text is like "Dec 4"; the year is
    inferred (December rolls back to the previous year in January)."""
    if header_date_idx is None or header_date_idx >= len(cells):
        return None
    txt = cells[header_date_idx].get_text(' ', strip=True)
    m = re.search(r'([A-Z][a-z]{2})\s+(\d{1,2})$', txt)
    if not m:
        return None
    try:
        md = datetime.strptime(f"{m.group(1)} {m.group(2)}", '%b %d')
    except ValueError:
        return None
    today = datetime.utcnow()
    obs = md.replace(year=today.year)
    if obs > today + __import__('datetime').timedelta(days=1):
        obs = obs.replace(year=today.year - 1)
    return obs.strftime('%Y-%m-%d')


def _port_slug(name):
    slug = name.lower().strip().replace(' ', '_')
    return PORT_NAME_MAP.get(slug)


def parse_tables(soup):
    """Grade-per-column tables. Returns [{date, port, fuel_grade, price_usd_mt}]."""
    out = []
    port_names = set(PORT_NAME_MAP.values())
    for table in soup.find_all('table'):
        headers = [th.get_text(' ', strip=True).upper() for th in table.find_all('th')]
        if not headers or 'VLSFO' not in headers:
            continue
        grade_idx = {}
        for col_label, csv_grade in COLUMN_GRADES:
            if col_label in headers:
                grade_idx[headers.index(col_label)] = csv_grade
        if not grade_idx:
            continue
        date_idx = headers.index('') if '' in headers else None
        if date_idx is None:
            # header date cell carries a class rather than text
            for i, th in enumerate(table.find_all('th')):
                if 'col-date' in (th.get('class') or []):
                    date_idx = i
                    break
        for tr in table.find_all('tr'):
            cells = tr.find_all(['td', 'th'])
            if len(cells) <= max(grade_idx):
                continue
            slug = _port_slug(cells[0].get_text(' ', strip=True))
            if slug not in port_names:
                continue
            row_date = _row_date(cells, date_idx)
            if not row_date:
                continue
            for i, csv_grade in grade_idx.items():
                px = parse_price_cell(cells[i].get_text(' ', strip=True))
                if px is None or not (10 < px < 2500):
                    continue
                out.append({'date': row_date, 'port': slug, 'fuel_grade': csv_grade,
                            'price_usd_mt': px})
    return out


# Composite series the chart blob carries (region tables do not list them).
CHART_COMPOSITES = (
    ('Global Average Bunker', 'global_average_bunker_price'),
    ('Global 20 Ports Average', 'global_20_ports_average'),
    ('Global 4 Ports Average', 'global_4_ports_average'),
)


def parse_chart_composites(html):
    """Pull the last point of each global composite series out of the page's
    inline `const CHART = {...}` blob. Returns rows keyed by each point's own
    date, so a day the page has not yet refreshed simply adds nothing."""
    m = re.search(r'const\s+CHART\s*=\s*(\{.*?\})\s*;\s*const\s+', html, re.S)
    blob = m.group(1) if m else None
    if not blob:
        return []
    try:
        chart = json.loads(blob)
    except ValueError:
        return []
    out = []
    for grade_key, label in (('VLSFO', 'VLSFO'), ('IFO380', 'IFO380'), ('MGO', 'MGO')):
        for series in chart.get(grade_key) or []:
            name = series.get('name')
            slug = dict(CHART_COMPOSITES).get(name)
            if not slug:
                continue
            pts = [p for p in series.get('data') or [] if isinstance(p, list) and len(p) >= 2]
            if not pts:
                continue
            ts_ms, px = pts[-1]
            try:
                px = float(px) if px is not None else None
                ts_ms = float(ts_ms)
            except (TypeError, ValueError):
                continue
            obs_date = datetime.utcfromtimestamp(ts_ms / 1000.0).strftime('%Y-%m-%d')
            if px is None or not (10 < px < 2500):
                continue
            out.append({'date': obs_date, 'port': slug, 'fuel_grade': label,
                        'price_usd_mt': float(px)})
    return out


def parse_port_chart(html, slug, since):
    """Daily points on/after `since` from a page's PORT_CHART blob."""
    m = re.search(r'const\s+PORT_CHART\s*=\s*', html)
    if not m:
        return []
    try:
        chart, _ = json.JSONDecoder().raw_decode(html[m.end():])
    except ValueError:
        return []
    out = []
    for site_grade, csv_grade in (('VLSFO', 'VLSFO'), ('IFO380', 'IFO380'), ('MGO', 'MGO')):
        for pt in chart.get(site_grade) or []:
            if not (isinstance(pt, list) and len(pt) >= 2 and pt[1] is not None):
                continue
            try:
                obs = datetime.utcfromtimestamp(float(pt[0]) / 1000.0).strftime('%Y-%m-%d')
                px = float(pt[1])
            except (TypeError, ValueError):
                continue
            if obs >= since and 10 < px < 2500:
                out.append({'date': obs, 'port': slug, 'fuel_grade': csv_grade, 'price_usd_mt': px})
    return out


def parse_page(html, port):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, 'lxml')
    return parse_tables(soup) + parse_chart_composites(html)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--rewrite-since', help='YYYY-MM-DD: replace chart-backed series from this date')
    args = ap.parse_args(argv)

    existing = set()
    rows_existing = []
    if os.path.exists(OUT_PATH):
        with open(OUT_PATH, encoding='utf-8', newline='') as f:
            for row in csv.DictReader(f):
                rows_existing.append(row)
                existing.add((row['date'], row['port'], row['fuel_grade']))
    before = len(rows_existing)

    # 1. Per-series history charts (authoritative dates and values).
    since = args.rewrite_since or (datetime.utcnow() - __import__('datetime').timedelta(days=HEAL_DAYS)).strftime('%Y-%m-%d')
    chart_rows, chart_slugs = {}, set()
    for slug, path in CHART_PAGES.items():
        time.sleep(PAGE_PAUSE_S)
        resp = fetch_with_retry(SITE + path)
        pts = parse_port_chart(resp.text, slug, since) if resp is not None else []
        if not pts:
            print(f"[warn] {slug}: no PORT_CHART points since {since}", file=sys.stderr)
            continue
        chart_slugs.add(slug)
        for r in pts:
            chart_rows[(r['date'], r['port'], r['fuel_grade'])] = r
        print(f"[ok] {slug}: {len(pts)} chart points since {since}")
    healed = 0
    if args.rewrite_since:
        rows_existing = [r for r in rows_existing if not (r['port'] in chart_slugs and r['date'] >= since)]
    by_key = {(r['date'], r['port'], r['fuel_grade']): r for r in rows_existing}
    for key, r in chart_rows.items():
        old = by_key.get(key)
        if old is None or abs(float(old['price_usd_mt']) - r['price_usd_mt']) > 1e-9:
            healed += 1
        by_key[key] = r
    rows_existing = list(by_key.values())
    existing = set(by_key)

    added = 0
    for port, url in PAGES:
        resp = fetch_with_retry(url)
        if resp is None:
            print(f"[BLOCKED/FAIL] {port}: unreachable", file=sys.stderr)
            continue
        parsed = parse_page(resp.text, port)
        if not parsed:
            print(f"[FORMAT-CHANGED] {port}: no price rows recognized", file=sys.stderr)
            continue
        for row in parsed:
            key = (row['date'], row['port'], row['fuel_grade'])
            if key not in existing:
                rows_existing.append(row)
                existing.add(key)
                added += 1
        print(f"[ok] {port}: {len(parsed)} price cells parsed")

    rows_existing.sort(key=lambda r: (r['date'], r['port'], r['fuel_grade']))
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    tmp = OUT_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows_existing)
    import shutil as _sh
    _sh.move(tmp, OUT_PATH)
    print(f"[ok] bunker_prices_daily.csv: {before} -> {len(rows_existing)} rows (+{added} from tables, {healed} written from charts)")
    return 0


if __name__ == '__main__':
    sys.exit(main())
