#!/usr/bin/env python3
"""
Target 5 — China Demand & Partner Origin Ingestion Engine (GACC / chinadata.live)
================================================================================
Fetches official monthly China customs import/export totals and partner-country
breakdowns from chinadata.live public SSR pages and category data payloads:

1. Iron ore (HS 2601) — Capesize demand (#1 driver, C3 Brazil vs C5 Australia)
2. Coal (HS 2701) — Panamax / Supramax
3. Bauxite (HS 26060000) — Capesize / Supramax
4. Alumina (HS 28182000) — Handymax / Supramax
5. Soybeans (HS 1201) — Panamax grain (Brazil vs US harvest swing)
6. Crude oil (HS 2709) — VLCC demand
7. LNG / LPG (HS 2711) — Gas carrier demand
8. Mineral / Nitrogenous Fertiliser (HS 3102) — Handysize / Supramax
9. NPK Fertilisers (HS 3105) — Handysize / Supramax
10. Steel products (HS 72, flow=export for demand series; flow=import for partner inbox)

Note: chinadata.live retired its legacy `/api/v2/trade/hs/...` JSON route in
2026-10 and moved the exact same GACC payloads into public SSR pages
(`https://chinadata.live/china-trade/hs/{hs}/?flow={flow}`) and bilateral
pages (`https://chinadata.live/china-trade/hs/{hs}/{slug}/?flow={flow}`),
plus full chapter partner breakdowns under
`/trade-page-data/{release}/categories/{chapter}.json`.

Outputs:
- data/commodities/china_customs_monthly_imports.csv
- data/commodities/china_customs_partners_summary.json
- data/commodities/china_customs_guinea_bauxite_partner_usd.csv
- data/commodities/inbox/china_partner_imports_<YYYY-MM>.csv (when --write-inbox-from is set)
"""

from __future__ import annotations

import argparse
import csv
import html as html_lib
import json
import logging
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
COMMODITIES_DIR = REPO_ROOT / "data" / "commodities"
COMMODITIES_DIR.mkdir(parents=True, exist_ok=True)
INBOX_DIR = COMMODITIES_DIR / "inbox"
OUT_CSV = COMMODITIES_DIR / "china_customs_monthly_imports.csv"
OUT_PARTNERS_JSON = COMMODITIES_DIR / "china_customs_partners_summary.json"
OUT_GUINEA_USD_CSV = COMMODITIES_DIR / "china_customs_guinea_bauxite_partner_usd.csv"
MANIFEST_FILE = REPO_ROOT / "data" / "provenance" / "manifest.json"

BASE_URL = "https://chinadata.live"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
}

REQUEST_DELAY_SEC = 0.12
MAX_PARTNER_PAGES = 45
COVERAGE_STOP_RATIO = 0.994

COMMODITY_SPECS = [
    {
        "hs_code": "2601",
        "partner_hs": "2601",
        "chapter": "26",
        "commodity": "Iron ore",
        "flow": "import",
        "shipping_class": "Capesize",
        "rationale": "Primary Capesize driver; captures Australia C5 vs Brazil C3 origin split",
    },
    {
        "hs_code": "2701",
        "partner_hs": "2701",
        "chapter": "27",
        "commodity": "Coal",
        "flow": "import",
        "shipping_class": "Panamax / Supramax",
        "rationale": "Key Panamax/Supramax lane; Indonesia & Australia thermal/coking coal imports",
    },
    {
        "hs_code": "26060000",
        "partner_hs": "2606",
        "chapter": "26",
        "commodity": "Bauxite",
        "flow": "import",
        "shipping_class": "Capesize / Supramax",
        "rationale": "Validates Guinea mirror from demand side; Guinea SMB/Chalco destination",
    },
    {
        "hs_code": "28182000",
        "partner_hs": "28182000",
        "chapter": "28",
        "commodity": "Alumina",
        "flow": "import",
        "shipping_class": "Handymax / Supramax",
        "rationale": "Pairs with bauxite; smelter feed imports",
    },
    {
        "hs_code": "1201",
        "partner_hs": "1201",
        "chapter": "12",
        "commodity": "Soybeans",
        "flow": "import",
        "shipping_class": "Panamax",
        "rationale": "Major Panamax agricultural demand; Brazil vs US seasonal swing",
    },
    {
        "hs_code": "2709",
        "partner_hs": "2709",
        "chapter": "27",
        "commodity": "Crude oil",
        "flow": "import",
        "shipping_class": "VLCC",
        "rationale": "Key VLCC driver; Arabian Gulf & Atlantic Basin flows into China",
    },
    {
        "hs_code": "2711",
        "partner_hs": "2711",
        "chapter": "27",
        "commodity": "LNG / LPG",
        "flow": "import",
        "shipping_class": "Gas carrier",
        "rationale": "Seaborne LNG and LPG import demand from Australia, Qatar, US",
    },
    {
        "hs_code": "3102",
        "partner_hs": "3102",
        "chapter": "31",
        "commodity": "Fertiliser (Nitrogenous)",
        "flow": "import",
        "shipping_class": "Handysize / Supramax",
        "rationale": "Minor bulk chemical fertilisers",
    },
    {
        "hs_code": "3105",
        "partner_hs": "3105",
        "chapter": "31",
        "commodity": "Fertilisers (NPK)",
        "flow": "import",
        "shipping_class": "Handysize / Supramax",
        "rationale": "Minor bulk compound fertilisers",
    },
    {
        "hs_code": "72",
        "partner_hs": "72",
        "chapter": "72",
        "commodity": "Steel products",
        "flow": "export",
        "shipping_class": "Supramax / Handysize",
        "rationale": "China seaborne steel export outbound driver for geared bulkers",
    },
]

MONTH_ABBR = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}


def make_session() -> requests.Session:
    sess = requests.Session()
    sess.headers.update(HEADERS)
    return sess


def fetch_with_retry(sess: requests.Session, url: str, retries: int = 4, timeout: int = 25) -> requests.Response:
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            r = sess.get(url, timeout=timeout)
            if r.status_code == 429 or 500 <= r.status_code < 600:
                wait = min(30.0, 2.0 * (2 ** attempt))
                logging.warning("HTTP %s on %s; retrying in %.1fs", r.status_code, url, wait)
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r
        except Exception as exc:
            last_exc = exc
            wait = min(20.0, 1.5 * (2 ** attempt))
            logging.warning("GET %s failed (%s); retry %d/%d in %.1fs", url, exc, attempt + 1, retries, wait)
            time.sleep(wait)
    raise RuntimeError(f"Failed fetching {url}: {last_exc}") from last_exc


def extract_bootstrap_json(html_text: str) -> dict:
    m = re.search(r'<script[^>]*id="hs-runtime-bootstrap"[^>]*>(.*?)</script>', html_text, re.S)
    if m:
        return json.loads(m.group(1))
    # Chapter 72 uses an inline JSON script containing breakdown / breakdown_url
    for script in re.findall(r"<script[^>]*>(.*?)</script>", html_text, re.S):
        s = script.strip()
        if s.startswith("{") and ('"breakdown_url"' in s or '"latest_monthly"' in s):
            return json.loads(s)
    raise ValueError("No bootstrap trade JSON found in HTML page")


def extract_canonical_url(html_text: str) -> str:
    m = re.search(r'<link\s+rel="canonical"\s+href="([^"]+)"', html_text)
    return m.group(1) if m else ""


def extract_country_name_from_title(html_text: str, slug: str) -> str:
    m = re.search(r"<title>(.*?)</title>", html_text, re.S)
    if m:
        t = html_lib.unescape(m.group(1))
        m2 = re.search(r"from\s+(.+?)\s*\|", t)
        if m2:
            return m2.group(1).strip()
        m3 = re.search(r"with\s+(.+?)\s*\|", t)
        if m3:
            return m3.group(1).strip()
    return slug.replace("-", " ").title()


def fetch_category_json(sess: requests.Session, release_version: str, chapter: str) -> dict:
    url = f"{BASE_URL}/trade-page-data/{release_version}/categories/{chapter}.json"
    logging.info("Fetching chapter %s partner index: %s", chapter, url)
    r = fetch_with_retry(sess, url, timeout=30)
    return r.json()


def build_chapter_slug_index(cat_data: dict, flow: str) -> tuple[dict[str, str], list[str], dict[str, dict[str, float]]]:
    """
    Returns:
      - slug_to_name: {slug: country_name}
      - ranked_slugs: slugs sorted descending by recent (latest 6 months) trade value
      - monthly_partner_usd: {month: {partner_name: usd}} for chapter-level rows
    """
    flow_code = "E" if flow == "export" else "I"
    months = cat_data.get("months") or []
    recent_months = set(months[-6:]) if months else set()
    slug_to_name: dict[str, str] = {}
    recent_totals: dict[str, float] = defaultdict(float)
    all_totals: dict[str, float] = defaultdict(float)
    monthly_partner_usd: dict[str, dict[str, float]] = defaultdict(dict)

    for row in cat_data.get("rows") or []:
        if row.get("d") != flow_code:
            continue
        slug = str(row.get("slug") or "").strip()
        name = str(row.get("c") or "").strip()
        mon = str(row.get("m") or "").strip()
        val = float(row.get("v") or 0)
        if not slug or not name or not mon or val <= 0:
            continue
        slug_to_name[slug] = name
        all_totals[slug] += val
        if mon in recent_months:
            recent_totals[slug] += val
        monthly_partner_usd[mon][name] = monthly_partner_usd[mon].get(name, 0.0) + val

    ranked_slugs = sorted(
        slug_to_name.keys(),
        key=lambda s: (-recent_totals.get(s, 0.0), -all_totals.get(s, 0.0), s),
    )
    return slug_to_name, ranked_slugs, monthly_partner_usd


def parse_hs8_share_table(html_text: str, target_year: int) -> dict[str, float]:
    """Parse Table 2 monthly shares ('Jan'..'Dec' for target_year) from an 8-digit partner page."""
    out: dict[str, float] = {}
    tables = re.findall(r"<table[^>]*>.*?</table>", html_text, re.S)
    year_hdr = f"{target_year} share"
    for tbl in tables:
        if year_hdr not in tbl:
            continue
        headers = [
            re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
            for c in re.findall(r"<th[^>]*>(.*?)</th>", tbl, re.S)
        ]
        try:
            col_idx = headers.index(year_hdr)
        except ValueError:
            col_idx = 2
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbl, re.S):
            cells = [
                re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)
            ]
            if len(cells) <= col_idx:
                continue
            mon_abbr = cells[0][:3]
            if mon_abbr not in MONTH_ABBR:
                continue
            val_str = cells[col_idx].replace(",", "").strip()
            if val_str.endswith("%"):
                try:
                    pct = float(val_str[:-1])
                    if pct > 0:
                        mon = f"{target_year}-{MONTH_ABBR[mon_abbr]:02d}"
                        out[mon] = pct
                except ValueError:
                    pass
        if out:
            break
    return out


def fetch_partner_monthly_values(
    sess: requests.Session,
    hs: str,
    partner_hs: str,
    flow: str,
    candidate_slugs: list[str],
    slug_to_name: dict[str, str],
    monthly_totals: dict[str, float],
    latest_month: str,
    latest_partners_seed: list[dict],
    max_pages: int = MAX_PARTNER_PAGES,
) -> dict[str, dict[str, float]]:
    """
    Fetch partner monthly USD values for `hs`.
    Returns {month: {partner_name: value_usd}}.
    """
    partner_monthly: dict[str, dict[str, float]] = defaultdict(dict)

    # Seed latest_month with exact official top-5 integers from bootstrap payload
    for p in latest_partners_seed:
        pname = str(p.get("partner_name") or "").strip()
        pval = float(p.get("value_usd") or 0)
        pmon = str(p.get("latest_month") or latest_month).strip()
        if pname and pval > 0 and pmon:
            partner_monthly[pmon][pname] = pval

    latest_total = monthly_totals.get(latest_month, 0.0)
    is_hs8_share_only = len(partner_hs) == 8
    target_year = int(latest_month[:4]) if re.match(r"^\d{4}-\d{2}$", latest_month) else datetime.now(timezone.utc).year

    checked = 0
    for slug in candidate_slugs:
        if checked >= max_pages:
            break
        if checked >= 15 and latest_total > 0:
            captured_latest = sum(partner_monthly.get(latest_month, {}).values())
            if captured_latest / latest_total >= COVERAGE_STOP_RATIO:
                break

        url = f"{BASE_URL}/china-trade/hs/{partner_hs}/{slug}/?flow={flow}"
        try:
            time.sleep(REQUEST_DELAY_SEC)
            r = fetch_with_retry(sess, url, retries=3, timeout=20)
        except Exception as exc:
            logging.warning("Skipping %s/%s: %s", partner_hs, slug, exc)
            continue

        checked += 1
        canonical = extract_canonical_url(r.text)
        if f"/{slug}/" not in canonical:
            # Page fell back to all-partners view; this country has no dedicated partner series
            continue

        pname = slug_to_name.get(slug) or extract_country_name_from_title(r.text, slug)

        # Preferred path: 4-digit bilateral pages embed complete monthly JSON (`2015-01` -> latest)
        found_json = False
        for script in re.findall(r"<script[^>]*>(.*?)</script>", r.text, re.S):
            if '"monthly"' in script and '"hs_code"' not in script:
                try:
                    pdata = json.loads(script)
                except json.JSONDecodeError:
                    continue
                for pt in pdata.get("monthly") or []:
                    mon = str(pt.get("month") or "")
                    val = float(pt.get("value_usd") or 0)
                    if mon and val > 0:
                        # Keep exact top-5 seed if same month & already present cleanly, otherwise update
                        partner_monthly[mon][pname] = val
                found_json = True
                break

        if not found_json and is_hs8_share_only:
            # 8-digit bilateral pages publish exact current-year share percentages in Table 2
            shares = parse_hs8_share_table(r.text, target_year)
            for mon, share_pct in shares.items():
                # Never overwrite exact integer seed from bootstrap latest_partners
                if mon == latest_month and pname in partner_monthly.get(mon, {}):
                    continue
                tot = monthly_totals.get(mon, 0.0)
                if tot > 0:
                    partner_monthly[mon][pname] = round(tot * (share_pct / 100.0), 1)

    return partner_monthly


def discover_release_version(sess: requests.Session) -> str:
    r = fetch_with_retry(sess, f"{BASE_URL}/china-trade/hs/72/?flow=export", timeout=25)
    boot = extract_bootstrap_json(r.text)
    burl = boot.get("breakdown_url") or ""
    m = re.search(r"/trade-page-data/([^/]+)/", burl)
    if m:
        return m.group(1)
    r2 = fetch_with_retry(sess, f"{BASE_URL}/china-trade/hs/2601/?flow=import", timeout=25)
    boot2 = extract_bootstrap_json(r2.text)
    rel = (boot2.get("source_zero_coverage") or {}).get("source_release_version")
    if not rel:
        raise RuntimeError("Could not discover chinadata.live source_release_version")
    return rel


def load_existing_inbox_months() -> set[str]:
    done = set()
    for d in (INBOX_DIR, INBOX_DIR / "processed"):
        if d.exists():
            for p in d.glob("china_partner_imports_*.csv"):
                m = re.search(r"(\d{4}-\d{2})", p.name)
                if m:
                    done.add(m.group(1))
    return done


def process_all_commodities(write_inbox_from: str | None = None, overwrite_inbox: bool = False) -> None:
    sess = make_session()
    release_version = discover_release_version(sess)
    logging.info("Discovered chinadata.live release version: %s", release_version)

    # Fetch category JSONs once per chapter
    category_cache: dict[str, dict] = {}
    for ch in sorted({s["chapter"] for s in COMMODITY_SPECS}):
        try:
            category_cache[ch] = fetch_category_json(sess, release_version, ch)
        except Exception as exc:
            logging.warning("Failed fetching chapter %s JSON: %s", ch, exc)
            category_cache[ch] = {}

    all_rows: list[dict] = []
    partners_summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "General Administration of Customs of the People's Republic of China (GACC)",
        "api_provider": f"chinadata.live SSR + trade-page-data ({release_version})",
        "commodities": {},
    }

    # Collect per-month partner import rows for optional inbox export: {(month, hs_code, partner): value_usd}
    inbox_records: dict[str, list[dict]] = defaultdict(list)
    guinea_bauxite_series: dict[str, tuple[float, float]] = {}  # month -> (guinea_usd, total_usd)

    for spec in COMMODITY_SPECS:
        hs = spec["hs_code"]
        partner_hs = spec["partner_hs"]
        chapter = spec["chapter"]
        commodity_name = spec["commodity"]
        flow = spec["flow"]
        shipping_class = spec["shipping_class"]

        source_url = f"{BASE_URL}/china-trade/hs/{hs}/?flow={flow}"
        logging.info("Fetching %s (HS %s, %s) from %s", commodity_name, hs, flow, source_url)
        try:
            r = fetch_with_retry(sess, source_url, timeout=25)
            payload = extract_bootstrap_json(r.text)
        except Exception as exc:
            logging.error("Failed fetching HS %s: %s", hs, exc)
            continue

        cat_data = category_cache.get(chapter, {})
        slug_to_name, ranked_slugs, cat_monthly_partners = build_chapter_slug_index(cat_data, flow)

        # Also extract chapter 72 import partners for the inbox CSV
        cat_import_partners: dict[str, dict[str, float]] = {}
        if hs == "72":
            _, _, cat_import_partners = build_chapter_slug_index(cat_data, "import")

        monthly_pts = payload.get("monthly") or []
        monthly_totals: dict[str, float] = {}
        for pt in monthly_pts:
            if "year" in pt and "month" in pt and isinstance(pt["month"], int):
                mon = f"{int(pt['year']):04d}-{int(pt['month']):02d}"
                val = pt.get("exports") if flow == "export" else pt.get("imports")
            else:
                mon = str(pt.get("month") or "")
                val = pt.get("value_usd")
            if re.match(r"^\d{4}-\d{2}$", mon) and val is not None and float(val) > 0:
                monthly_totals[mon] = float(val)

        if not monthly_totals:
            logging.error("No monthly totals parsed for HS %s", hs)
            continue

        latest_month = max(monthly_totals.keys())

        if hs == "72":
            partner_monthly = cat_monthly_partners
            # Compute all-time top partners from full history of chapter 72 exports
            all_time_totals: dict[str, float] = defaultdict(float)
            for mon, pmap in partner_monthly.items():
                if mon >= "2018-01":
                    for pn, pv in pmap.items():
                        all_time_totals[pn] += pv
            grand_total = sum(v for m, v in monthly_totals.items() if m >= "2018-01") or sum(all_time_totals.values())
            top_partners = [
                {
                    "partner_name": pn,
                    "share": (pv / grand_total) if grand_total else 0.0,
                    "value_usd": round(pv),
                }
                for pn, pv in sorted(all_time_totals.items(), key=lambda kv: -kv[1])[:10]
            ]
            latest_pmap = partner_monthly.get(latest_month, {})
            lat_tot = monthly_totals.get(latest_month, 0.0) or sum(latest_pmap.values())
            latest_partners = [
                {
                    "partner_name": pn,
                    "share": (pv / lat_tot) if lat_tot else 0.0,
                    "value_usd": round(pv),
                    "partner_rank": i + 1,
                }
                for i, (pn, pv) in enumerate(sorted(latest_pmap.items(), key=lambda kv: -kv[1])[:10])
            ]
            coverage = {
                "first_month": min(m for m in monthly_totals if m >= "2018-01"),
                "latest_month": latest_month,
                "partner_count": len(all_time_totals),
                "total_value_usd": round(grand_total),
                "observed_month_count": len([m for m in monthly_totals if m >= "2018-01"]),
            }
        else:
            coverage = payload.get("coverage", {})
            top_partners = payload.get("top_partners") or []
            latest_partners_seed = payload.get("latest_partners") or []

            # Prioritised candidate slugs for this HS code
            linked_slugs = re.findall(rf"/china-trade/hs/{re.escape(hs)}/([a-z0-9-]+)/", r.text)
            seed_slugs = (
                [p.get("country_slug") for p in latest_partners_seed]
                + [p.get("country_slug") for p in top_partners]
                + [p.get("country_slug") for p in (payload.get("growth_discovery") or {}).get("rows", [])]
                + linked_slugs
            )
            seen: set[str] = set()
            candidate_slugs: list[str] = []
            for s in seed_slugs + ranked_slugs:
                if s and s not in seen:
                    seen.add(s)
                    candidate_slugs.append(s)

            # Seed country names from bootstrap
            for p in latest_partners_seed + top_partners + ((payload.get("growth_discovery") or {}).get("rows") or []):
                sl = p.get("country_slug")
                nm = p.get("partner_name") or p.get("country_name")
                if sl and nm:
                    slug_to_name[sl] = nm

            max_p = 20 if partner_hs == "28182000" else MAX_PARTNER_PAGES
            partner_monthly = fetch_partner_monthly_values(
                sess=sess,
                hs=hs,
                partner_hs=partner_hs,
                flow=flow,
                candidate_slugs=candidate_slugs,
                slug_to_name=slug_to_name,
                monthly_totals=monthly_totals,
                latest_month=latest_month,
                latest_partners_seed=latest_partners_seed,
                max_pages=max_p,
            )

            latest_pmap = partner_monthly.get(latest_month, {})
            lat_tot = monthly_totals.get(latest_month, 0.0) or sum(latest_pmap.values())
            if latest_pmap:
                latest_partners = [
                    {
                        "partner_name": pn,
                        "share": (pv / lat_tot) if lat_tot else 0.0,
                        "value_usd": round(pv),
                        "partner_rank": i + 1,
                    }
                    for i, (pn, pv) in enumerate(sorted(latest_pmap.items(), key=lambda kv: -kv[1])[:10])
                ]
            else:
                latest_partners = latest_partners_seed

        # Track Guinea bauxite monthly USD for china_customs_guinea_bauxite_partner_usd.csv
        if hs == "26060000":
            for mon, tot_usd in monthly_totals.items():
                if mon >= "2018-01":
                    g_usd = partner_monthly.get(mon, {}).get("Guinea")
                    if g_usd and g_usd > 0:
                        guinea_bauxite_series[mon] = (g_usd, tot_usd)

        # Populate partners summary metadata
        partners_summary["commodities"][hs] = {
            "commodity": commodity_name,
            "flow": flow,
            "shipping_class": shipping_class,
            "rationale": spec["rationale"],
            "coverage": coverage,
            "total_monthly_points": len(monthly_totals),
            "latest_month": latest_month,
            "top_partners_all_time": [
                {
                    "partner": p.get("partner_name"),
                    "share_pct": round(float(p.get("share", 0)) * 100, 2),
                    "value_usd": p.get("value_usd"),
                }
                for p in top_partners[:10]
            ],
            "latest_partners": [
                {
                    "partner": p.get("partner_name"),
                    "share_pct": round(float(p.get("share", 0)) * 100, 2),
                    "value_usd": p.get("value_usd"),
                    "rank": p.get("partner_rank"),
                }
                for p in latest_partners[:10]
            ],
            "source_url": source_url,
        }

        # Populate inbox rows for months >= write_inbox_from
        if write_inbox_from:
            import_map = cat_import_partners if hs == "72" else partner_monthly
            for mon, pmap in sorted(import_map.items()):
                if mon < write_inbox_from or mon > latest_month:
                    continue
                for pn, pv in sorted(pmap.items(), key=lambda kv: -kv[1]):
                    if pv > 0:
                        inbox_records[mon].append({
                            "month": mon,
                            "hs_code": hs,
                            "partner": pn,
                            "quantity": "",
                            "quantity_unit": "",
                            "value_usd": round(pv, 1) if isinstance(pv, float) and not pv.is_integer() else int(round(pv)),
                        })

        for mon, value_usd in sorted(monthly_totals.items()):
            # Match original historical span starting 2018-01 (and 2021-01 for 26060000/28182000 unless earlier needed)
            if mon < "2018-01":
                continue
            pmap = partner_monthly.get(mon, {})
            if pmap:
                ranked_m = sorted(pmap.items(), key=lambda kv: -kv[1])
                top_m = [f"{pn} ({100.0 * pv / value_usd:.1f}%)" for pn, pv in ranked_m[:3]] + ["", "", ""]
                p1, p2, p3 = top_m[0], top_m[1], top_m[2]
                p_cnt = len(pmap)
            else:
                # No partner split for this month: leave the partner columns blank.
                # (All-time top partners must never be printed as a month's partners.)
                p1, p2, p3 = "", "", ""
                p_cnt = 0

            all_rows.append({
                "date": f"{mon}-01",
                "hs_code": hs,
                "commodity": commodity_name,
                "flow": flow,
                "shipping_class": shipping_class,
                "value_usd": float(value_usd),
                "partner_count": int(p_cnt),
                "top_partner_1": p1,
                "top_partner_2": p2,
                "top_partner_3": p3,
                "source_url": source_url,
                "publisher": "General Administration of Customs (GACC) / chinadata.live",
                "method": (f"GACC Official Release (chinadata.live SSR + trade-page-data {release_version})"
                           + ("; partner values = published monthly partner share x month total"
                              if (pmap and len(str(partner_hs)) == 8) else "")),
            })

    if not all_rows:
        logging.error("No data rows acquired!")
        sys.exit(1)

    df_new = pd.DataFrame(all_rows)
    if OUT_CSV.exists():
        df_old = pd.read_csv(OUT_CSV, dtype={"hs_code": str})
        df_old = df_old[df_old["date"].astype(str).str.match(r"^\d{4}-\d{2}-\d{2}$")]
        df_old = df_old[pd.to_numeric(df_old["value_usd"], errors="coerce") > 0]
        key = ["date", "hs_code", "flow"]
        df_old["hs_code"] = df_old["hs_code"].astype(str).str.strip()
        df_new["hs_code"] = df_new["hs_code"].astype(str).str.strip()
        # Keep any manually imported GACC export rows or newer GACC Monthly Bulletin rows untouched
        is_protected_manual = df_old["method"].astype(str).str.contains("inbox|user-supplied", case=False, na=False)
        keep_old = df_old[is_protected_manual | (~df_old.set_index(key).index.isin(df_new.set_index(key).index))]
        protected_keys = set(df_old[is_protected_manual].set_index(key).index)
        add_new = df_new[~df_new.set_index(key).index.isin(protected_keys)]
        df = pd.concat([keep_old, add_new], ignore_index=True)
    else:
        df = df_new

    df["partner_count"] = pd.to_numeric(df["partner_count"], errors="coerce").fillna(0).astype(int)
    df.sort_values(by=["commodity", "date"], inplace=True)
    df.to_csv(OUT_CSV, index=False, lineterminator="\n")
    logging.info("Saved %d verified monthly records to %s", len(df), OUT_CSV)

    with open(OUT_PARTNERS_JSON, "w", encoding="utf-8", newline="\n") as f:
        json.dump(partners_summary, f, indent=2, ensure_ascii=False)
    logging.info("Saved partner distribution metadata to %s", OUT_PARTNERS_JSON)

    if guinea_bauxite_series and OUT_GUINEA_USD_CSV.exists():
        update_guinea_partner_usd(guinea_bauxite_series, release_version)

    if write_inbox_from and inbox_records:
        existing_inbox = load_existing_inbox_months()
        INBOX_DIR.mkdir(parents=True, exist_ok=True)
        for mon, rows in sorted(inbox_records.items()):
            if not overwrite_inbox and mon in existing_inbox:
                logging.info("Inbox file for %s already exists/processed; skipping.", mon)
                continue
            out_path = INBOX_DIR / f"china_partner_imports_{mon}.csv"
            rows.sort(key=lambda x: (x["hs_code"], -float(x["value_usd"])))
            with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
                w = csv.DictWriter(fh, fieldnames=["month", "hs_code", "partner", "quantity", "quantity_unit", "value_usd"], lineterminator="\n")
                w.writeheader()
                w.writerows(rows)
            logging.info("Wrote %d partner rows to %s", len(rows), out_path)

    update_manifest(df)


def update_guinea_partner_usd(series: dict[str, tuple[float, float]], release_version: str) -> None:
    with open(OUT_GUINEA_USD_CSV, encoding="utf-8", newline="") as fh:
        rd = csv.DictReader(fh)
        fields = list(rd.fieldnames or ["period", "date", "guinea_usd", "china_total_usd", "guinea_value_share", "source"])
        rows = list(rd)

    by_period = {r["period"].strip(): r for r in rows if r.get("period")}
    added = 0
    for mon, (g_usd, tot_usd) in sorted(series.items()):
        # Preserve GACC/Comtrade historical rows up to 2026-08; only fill missing or newer months
        if mon in by_period and mon <= "2026-08":
            continue
        share = round(g_usd / tot_usd, 6) if tot_usd > 0 else 0.0
        by_period[mon] = {
            "period": mon,
            "date": f"{mon}-01",
            "guinea_usd": str(int(round(g_usd))),
            "china_total_usd": str(int(round(tot_usd))),
            "guinea_value_share": str(share),
            "source": f"chinadata.live SSR (HS 2606 Guinea / partner_code 221, {release_version})",
        }
        added += 1

    if added:
        out_rows = [by_period[k] for k in sorted(by_period.keys())]
        with open(OUT_GUINEA_USD_CSV, "w", encoding="utf-8", newline="\n") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
            w.writeheader()
            w.writerows(out_rows)
        logging.info("Updated %s (+%d months)", OUT_GUINEA_USD_CSV.name, added)


def update_manifest(df: pd.DataFrame) -> None:
    if not MANIFEST_FILE.exists():
        logging.warning("Manifest file not found: %s", MANIFEST_FILE)
        return
    with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    latest_date = str(df["date"].max())
    manifest["china_customs_monthly_imports"] = {
        "source": "General Administration of Customs (GACC) / chinadata.live",
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "latest_observation": latest_date,
        "rows_count": len(df),
        "status": "LIVE",
    }
    with open(MANIFEST_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, indent=2)
    logging.info("Updated provenance manifest.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch China Customs monthly totals & partner shares from chinadata.live SSR")
    parser.add_argument("--write-inbox-from", type=str, default="2026-09", help="Write china_partner_imports_YYYY-MM.csv for months >= YYYY-MM (empty to disable)")
    parser.add_argument("--overwrite-inbox", action="store_true", help="Overwrite existing inbox CSVs for matching months")
    args = parser.parse_args()
    try:
        process_all_commodities(write_inbox_from=args.write_inbox_from or None, overwrite_inbox=args.overwrite_inbox)
    except (requests.HTTPError, RuntimeError) as err:
        # chinadata.live answers 403 to GitHub-hosted runners (2026-12-07). fetch_with_retry wraps the HTTPError
        # in a RuntimeError (cause kept). Nothing is written, the committed data stays, and
        # check_data_freshness.py (China Customs Monthly Imports) still fails if it goes stale.
        exc = err if isinstance(err, requests.HTTPError) else err.__cause__
        if isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code == 403:
            msg = f"chinadata.live blocked this runner (403 on {exc.response.url}); kept committed data, refresh from a non-CI host"
            logging.warning(msg)
            print(f"::warning title=China partner origins blocked::{msg}", flush=True)
            return 0
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
