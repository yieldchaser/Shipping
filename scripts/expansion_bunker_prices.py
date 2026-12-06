#!/usr/bin/env python3
"""
Ship & Bunker Fuel Price Collector
==================================
Daily global-average and key-port bunker prices (VLSFO, MGO, IFS380) from
shipandbunker.com into data/bunkers/bunker_prices_daily.csv.

Schema:
    date,port,fuel_grade,price_usd_mt

Forward-accumulating daily snapshots: appends today's snapshot when a new date
key appears. Idempotent (existing date+port+grade keys never rewritten).
Graceful failure on layout changes / blocks with a stderr summary.
"""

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
    'fujairah': 'fujairah',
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


def parse_page(html, port):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, 'lxml')
    return parse_tables(soup) + parse_chart_composites(html)


def main():
    existing = set()
    rows_existing = []
    if os.path.exists(OUT_PATH):
        with open(OUT_PATH, encoding='utf-8', newline='') as f:
            for row in csv.DictReader(f):
                rows_existing.append(row)
                existing.add((row['date'], row['port'], row['fuel_grade']))
    before = len(rows_existing)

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
    print(f"[ok] bunker_prices_daily.csv: {before} -> {len(rows_existing)} rows (+{added})")
    return 0


if __name__ == '__main__':
    sys.exit(main())
