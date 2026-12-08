#!/usr/bin/env python3
"""
Multi-Source Public Bunker Price Extractor & Historical Backfill
================================================================
Harvests genuine, unauthenticated public bunker spot prices and history from
verified open sources and normalizes every record into IncrementalBunkerStore
schema without fabricating or interpolating missing observations:

1. Ship & Bunker public PORT_CHART pages (18 series: 12 physical ports incl.
   Antwerp, Gibraltar, Istanbul, Piraeus + 6 regional/global composites; 5y daily)
2. CPC Corporation, Taiwan Official Open Data XML (dataset 25578: Kaohsiung,
   Keelung, Taichung, Hualien, Suao)
3. BunkerFuelPrices.com port pages & daily market digests (53 non-S&B ports:
   dated spot tables + daily digests + 12-13w historical `Week of` tables)
4. Bulugo.com public `/prices.json` (verified non-S&B ports with ISO UTC date)
5. OilMonster.com regional tables (unlocks Vostochny Port, Lisbon, St Eustatius
   plus additional grades where dated >= 2026-10-24)
6. MABUX public daily sample across `/price-indications/1..7` (unlocks Cape
   Town, Guangzhou, Hambantota, Novorossiysk, St Petersburg, etc. where free)
"""

import concurrent.futures
import json
import logging
import os
import random
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

from bunker_pipeline.utils.normalizer import normalize_grade, validate_price

logger = logging.getLogger("FreeBunkerSources")

SITE_SB = "https://shipandbunker.com"
SITE_BFP = "https://bunkerfuelprices.com"
SITE_BULUGO = "https://bulugo.com"
SITE_MABUX = "https://mabux.com"
SITE_OILMONSTER = "https://www.oilmonster.com"
CPC_TAIWAN_XML_URL = (
    "https://vipmbr.cpc.com.tw/CPCSTN/ListPriceWebService.asmx/"
    "getCPCMarineFuelListPrice_International_XML"
)

VALID_MARKETS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "config",
    "valid_markets.json",
)

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# Verified unpaywalled Ship & Bunker PORT_CHART pages -> (port_code, port_name)
SB_PORT_CHART_PAGES: Dict[str, Tuple[str, str]] = {
    "/prices/apac/sea/sg-sin-singapore": ("SG SIN", "Singapore"),
    "/prices/apac/ea/cn-hok-hong-kong": ("CN HOK", "Hong Kong"),
    "/prices/emea/nwe/nl-rtm-rotterdam": ("NL RTM", "Rotterdam"),
    "/prices/emea/nwe/be-anr-antwerp": ("BE ANR", "Antwerp"),
    "/prices/emea/me/ae-fjr-fujairah": ("AE FJR", "Fujairah"),
    "/prices/emea/med/gi-gib-gibraltar": ("GI GIB", "Gibraltar"),
    "/prices/emea/med/tr-ist-istanbul": ("TR IST", "Istanbul"),
    "/prices/emea/med/gr-pir-piraeus": ("GR PIR", "Piraeus"),
    "/prices/am/usgac/us-hou-houston": ("US HOU", "Houston"),
    "/prices/am/namatl/us-nyc-new-york": ("US NYC", "New York"),
    "/prices/am/nampac/us-lax-la-long-beach": ("US LAX", "LA / Long Beach"),
    "/prices/am/samatl/br-ssz-santos": ("BR SSZ", "Santos"),
    "/prices/port/AV-AM": ("AV AM", "Americas Average"),
    "/prices/port/AV-APA": ("AV APA", "APAC Average"),
    "/prices/port/AV-EME": ("AV EME", "EMEA Average"),
    "/prices/port/AV-GLB": ("AV GLB", "Global Average Bunker Price"),
    "/prices/port/AV-G20": ("AV G20", "Global 20 Ports Average"),
    "/prices/port/AV-G04": ("AV G04", "Global 4 Ports Average"),
}

SB_PORT_CHART_CODES = {code for code, _ in SB_PORT_CHART_PAGES.values()}

# Verified BunkerFuelPrices port_code -> URL slug mappings for non-S&B ports
# (the 12 physical S&B PORT_CHART ports are already fed directly by Ship & Bunker).
BFP_PORT_SLUGS: Dict[str, str] = {
    "AR BHI": "bahia-blanca",
    "AR BUE": "buenos-aires",
    "BD CGP": "chittagong",
    "BR RIO": "rio-de-janeiro",
    "CA MTR": "montreal",
    "CA VAN": "vancouver",
    "CL VAP": "valparaiso",
    "CN SHA": "shanghai",
    "CN TAO": "qingdao",
    "CN ZOS": "zhoushan",
    "CO BAQ": "barranquilla",
    "DE BRV": "bremerhaven",
    "DE EME": "emden",
    "DE HAM": "hamburg",
    "DK SKA": "skagen",
    "EC GYE": "guayaquil",
    "EE MUU": "muuga",
    "EE TLL": "tallinn",
    "EG PSD": "port-said",
    "ES ALG": "algeciras",
    "ES HUV": "huelva",
    "ES LPA": "las-palmas",
    "ES VLC": "valencia",
    "IN BOM": "mumbai",
    "IN HAL": "haldia",
    "IN IXY": "kandla",
    "IN MAA": "chennai",
    "IN SIK": "sikka",
    "IT AUG": "augusta",
    "JM KIN": "kingston",
    "JP TYO": "tokyo",
    "KR INC": "inchon",
    "KR PUS": "busan",
    "LK CMB": "colombo",
    "LV RIX": "riga",
    "MT MLA": "malta",
    "MU PLU": "port-louis",
    "NO BGO": "bergen",
    "PA BLB": "panama",
    "PE CLL": "callao",
    "PH MNL": "manila",
    "RU LED": "st-petersburg",
    "RU NVS": "novorossiysk",
    "RU UST": "ust-luga",
    "SE GOT": "gothenburg",
    "TW KHH": "kaohsiung",
    "US CHS": "charleston",
    "US MSY": "new-orleans",
    "US ORF": "norfolk",
    "US PHL": "philadelphia",
    "US SEA": "seattle",
    "US SFO": "san-francisco",
    "ZA DUR": "durban",
}

# Verified Bulugo port_code -> URL slug mappings (excludes S&B PORT_CHART ports
# and country mismatches: la-libertat=France, st-petersburg=US typo).
BULUGO_PORT_SLUGS: Dict[str, str] = {
    "AR BHI": "bahia-blanca",
    "AR ZCM": "zona-comun",
    "BR RIO": "rio-de-janeiro",
    "CA MTR": "montreal",
    "CA VAN": "vancouver",
    "CL VAP": "valparaiso",
    "CN SHA": "shanghai",
    "CN TAO": "qingdao",
    "CN ZOS": "zhoushan",
    "DE BRV": "bremerhaven",
    "DE EME": "emden",
    "DE HAM": "hamburg",
    "DK SKW": "off-gothenberg-skaw",
    "EC GYE": "guayaquil",
    "EG PSD": "port-said",
    "ES ALG": "algeciras",
    "ES HUV": "huelva",
    "ES LPA": "las-palmas",
    "ES VLC": "valencia",
    "IN COK": "cochin",
    "IN HAL": "haldia",
    "IN IXY": "kandla",
    "IN MAA": "chennai",
    "IT AUG": "augusta",
    "JM KIN": "kingston",
    "JP TYO": "tokyo",
    "KR INC": "inchon",
    "KR PUS": "busan",
    "LK CMB": "colombo",
    "MT MLA": "malta",
    "MU PLU": "port-louis",
    "PA BLB": "balboa",
    "PE CLL": "callao",
    "PH MNL": "manila",
    "RU UST": "ust-luga",
    "SE GOT": "gothenburg",
    "TT POS": "trinidad",
    "TW KHH": "kaohsiung",
    "US CHS": "charleston",
    "US MSY": "new-orleans",
    "US ORF": "norfolk",
    "US PHL": "philadelphia",
    "US SEA": "seattle",
    "US SFO": "san-francisco",
    "ZA DUR": "durban",
}

# Verified MABUX free-sample normalized port names -> port_code (non-S&B ports)
MABUX_PORT_CODES: Dict[str, str] = {
    "cape town": "ZA CPT",
    "guangzhou (huangpu)": "CN CAN",
    "hambantota": "LK HAM",
    "hamburg": "DE HAM",
    "new orleans": "US MSY",
    "novorossiysk": "RU NVS",
    "panama canal": "PA BLB",
    "st petersburg": "RU LED",
}

MABUX_GRADE_HEADERS = {
    "380HSFO": "IFO380",
    "180HSFO": "IFO180",
    "VLS FO": "VLSFO",
    "VLSFO": "VLSFO",
    "ULS FO": "ULSFO",
    "ULSFO": "ULSFO",
    "MGO": "MGO",
    "MGO LS": "LSMGO",
    "MGOLS": "LSMGO",
    "LSMGO": "LSMGO",
}

CPC_PORT_MAP: Dict[str, List[str]] = {
    "kaohsiung": ["TW KHH"],
    "taichung": ["TW TXG"],
    "keelung": ["TW KEL"],
    "hualien, suao": ["TW HUN", "TW SUO"],
}

CPC_GRADE_MAP: Dict[str, str] = {
    "Marine Gas Oil": "MGO",
    "Low Sulfur Marine Residual Fuels MF-180(0.5%)": "VLSFO",
    "Marine Residual Fuels MF-380": "IFO380",
}

OILMONSTER_REGION_PATHS: List[str] = [
    "/bunker-fuel-prices/black-sea/39",
    "/bunker-fuel-prices/east-asia/246",
    "/bunker-fuel-prices/far-east-and-south-pacific/40",
    "/bunker-fuel-prices/mediterranean/41",
    "/bunker-fuel-prices/middle-east-and-africa/42",
    "/bunker-fuel-prices/north-america/43",
    "/bunker-fuel-prices/oceania/284",
    "/bunker-fuel-prices/south-america/45",
    "/bunker-fuel-prices/south-asia/46",
    "/bunker-fuel-prices/west-northern-europe/44",
]

OILMONSTER_PORT_CODES: Dict[str, str] = {
    "algeciras": "ES ALG",
    "balboa": "PA BLB",
    "barranquilla": "CO BAQ",
    "busan": "KR PUS",
    "capetown": "ZA CPT",
    "cape town": "ZA CPT",
    "charleston": "US CHS",
    "chittagong": "BD CGP",
    "durban": "ZA DUR",
    "incheon": "KR INC",
    "inchon": "KR INC",
    "lisbon": "PT LIS",
    "malta": "MT MLA",
    "muuga": "EE MUU",
    "novorossiysk": "RU NVS",
    "riga": "LV RIX",
    "st.eustatius": "AN EUX",
    "st eustatius": "AN EUX",
    "steustatius": "AN EUX",
    "tallinn": "EE TLL",
    "vostochniy": "RU VYP",
    "vostochny": "RU VYP",
}

BULUGO_JSON_NAME_TO_CODE: Dict[str, str] = {
    "Algeciras": "ES ALG",
    "Augusta": "IT AUG",
    "Bahia Blanca": "AR BHI",
    "Balboa": "PA BLB",
    "Bremerhaven": "DE BRV",
    "Busan": "KR PUS",
    "Callao": "PE CLL",
    "Charleston": "US CHS",
    "Chennai": "IN MAA",
    "Cochin": "IN COK",
    "Colombo": "LK CMB",
    "Durban": "ZA DUR",
    "Emden": "DE EME",
    "Gothenburg": "SE GOT",
    "Guayaquil": "EC GYE",
    "Haldia": "IN HAL",
    "Hamburg": "DE HAM",
    "Huelva": "ES HUV",
    "Inchon": "KR INC",
    "Kandla": "IN IXY",
    "Kaohsiung": "TW KHH",
    "Kingston": "JM KIN",
    "Las Palmas": "ES LPA",
    "Malta": "MT MLA",
    "Manila": "PH MNL",
    "Montreal": "CA MTR",
    "Muuga": "EE MUU",
    "New Orleans": "US MSY",
    "Norfolk": "US ORF",
    "Novorossiysk": "RU NVS",
    "Off Gothenberg/Skaw": "DK SKW",
    "Philadelphia": "US PHL",
    "Port Louis": "MU PLU",
    "Port Said": "EG PSD",
    "Qingdao": "CN TAO",
    "Riga": "LV RIX",
    "Rio de Janeiro": "BR RIO",
    "San Francisco": "US SFO",
    "Seattle": "US SEA",
    "Shanghai": "CN SHA",
    "Sikka": "IN SIK",
    "Tallinn": "EE TLL",
    "Tokyo": "JP TYO",
    "Trinidad": "TT POS",
    "Ust-Luga": "RU UST",
    "Valencia": "ES VLC",
    "Valparaiso": "CL VAP",
    "Vancouver": "CA VAN",
    "Zhoushan": "CN ZOS",
    "Zona Comun": "AR ZCM",
}

BFP_DIGEST_PORT_CODES: Dict[str, str] = {
    "Algeciras": "ES ALG",
    "Augusta": "IT AUG",
    "Buenos Aires": "AR BUE",
    "Busan": "KR PUS",
    "Callao": "PE CLL",
    "Charleston": "US CHS",
    "Chennai": "IN MAA",
    "Durban": "ZA DUR",
    "Haldia": "IN HAL",
    "Hamburg": "DE HAM",
    "Inchon": "KR INC",
    "Kandla": "IN IXY",
    "Kaohsiung": "TW KHH",
    "Kingston": "JM KIN",
    "Las Palmas": "ES LPA",
    "Malta": "MT MLA",
    "Muuga": "EE MUU",
    "Norfolk": "US ORF",
    "Panama (Balboa)": "PA BLB",
    "Port Said": "EG PSD",
    "Riga": "LV RIX",
    "Rio de Janeiro": "BR RIO",
    "Shanghai": "CN SHA",
    "Sikka": "IN SIK",
    "St. Petersburg": "RU LED",
    "Tallinn": "EE TLL",
    "Valencia": "ES VLC",
    "Valparaiso": "CL VAP",
    "Vancouver": "CA VAN",
    "Zhoushan": "CN ZOS",
}

# 38 ports that lack direct free spot quotes across public feeds, where
# BunkerFuelPrices publishes a numeric distance-weighted VLSFO estimate
# ("Estimated · VLSFO · not observed at <Port> ... $low–$high/MT").
# Explicitly excludes CO SMR (Santa Marta) and every S&B priority hub.
BFP_ESTIMATE_PORT_SLUGS: Dict[str, str] = {
    "AE KLF": "khor-fakkan",
    "BG VAR": "varna",
    "BR MAO": "manaus",
    "BR RIG": "rio-grande",
    "CA QUE": "quebec",
    "CL ANF": "antofagasta",
    "CL IQQ": "iquique",
    "CL SAI": "san-antonio",
    "CN DLC": "dalian",
    "CN NGB": "ningbo",
    "CN TSN": "tianjin",
    "CN XMN": "xiamen",
    "CO BUN": "buenaventura",
    "CO CTG": "cartagena",
    "ES BCN": "barcelona",
    "ES CEU": "ceuta",
    "ES SCT": "santa-cruz-de-tenerife",
    "IT GOA": "genoa",
    "JP OSA": "osaka",
    "NL AMS": "amsterdam",
    "NL FLU": "vlissingen",
    "NL TER": "terneuzen",
    "OM SLL": "salalah",
    "OM SOH": "sohar",
    "PA CTB": "cristobal",
    "PK BQM": "port-qasim",
    "PK KHI": "karachi",
    "PL GDN": "gdansk",
    "PL GDY": "gdynia",
    "PL SZZ": "szczecin",
    "PT SIE": "sines",
    "RO CND": "constanta",
    "TH BKK": "bangkok",
    "US PDX": "portland",
    "US SAV": "savannah",
    "UY MVD": "montevideo",
    "VN HPH": "haiphong",
    "VN SGN": "ho-chi-minh-city",
}


def load_port_names(path: str = VALID_MARKETS_PATH) -> Dict[str, str]:
    """Loads canonical {port_code: port_name} mapping from valid_markets.json."""
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return {m["code"]: m["name"] for m in json.load(f) if "code" in m and "name" in m}


def _http_get(
    url: str,
    session: Optional[requests.Session] = None,
    retries: int = 3,
    timeout: int = 20,
) -> Optional[str]:
    """Performs a polite HTTP GET with retries and returns response text or None."""
    sess = session or requests.Session()
    for attempt in range(1, retries + 1):
        try:
            resp = sess.get(url, headers=BROWSER_HEADERS, timeout=timeout)
            if resp.status_code == 200:
                return resp.text
            if resp.status_code == 404:
                return None
            logger.warning("HTTP %s for %s (attempt %d/%d)", resp.status_code, url, attempt, retries)
        except requests.RequestException as exc:
            logger.warning("Request error for %s: %s (attempt %d/%d)", url, exc, attempt, retries)
        if attempt < retries:
            time.sleep((1.5 ** attempt) + random.uniform(0.1, 0.5))
    return None


def _parse_float(text: str) -> Optional[float]:
    if not text:
        return None
    cleaned = text.replace("$", "").replace(",", "").replace(" ", "").strip()
    m = re.search(r"(-?\d+(?:\.\d+)?)", cleaned)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _is_valid_grade_price(grade: str, price: Optional[float]) -> bool:
    if price is None:
        return False
    if grade == "SS":
        return validate_price(price, min_val=5.0, max_val=3500.0)
    return validate_price(price, min_val=50.0, max_val=3000.0)


def _make_record(
    obs_date: str,
    port_code: str,
    port_name: str,
    grade: str,
    price_usd: float,
    source: str,
    delivery_term: str = "Prompt",
    low_usd: Optional[float] = None,
    high_usd: Optional[float] = None,
) -> dict:
    return {
        "observation_date": obs_date,
        "port_code": port_code,
        "port_name": port_name,
        "grade": grade,
        "delivery_term": delivery_term,
        "price_usd": round(float(price_usd), 2),
        "change_usd": None,
        "high_usd": round(float(high_usd), 2) if high_usd is not None else None,
        "low_usd": round(float(low_usd), 2) if low_usd is not None else None,
        "spread_usd": None,
        "unit": "USD/MT",
        "source": source,
    }


def parse_sb_port_chart_html(
    html: str,
    port_code: str,
    port_name: str,
    since: str = "2021-12-01",
) -> List[dict]:
    """Parses all grades from a Ship & Bunker page's inline `const PORT_CHART = {...}` blob."""
    m = re.search(r"const\s+PORT_CHART\s*=\s*", html)
    if not m:
        return []
    try:
        chart, _ = json.JSONDecoder().raw_decode(html[m.end():])
    except ValueError:
        return []
    if not isinstance(chart, dict):
        return []

    records: List[dict] = []
    for raw_grade, points in chart.items():
        if not isinstance(points, list):
            continue
        std_grade = normalize_grade(raw_grade)
        for pt in points:
            if not (isinstance(pt, list) and len(pt) >= 2 and pt[1] is not None):
                continue
            try:
                ts_ms = float(pt[0])
                px = float(pt[1])
            except (TypeError, ValueError):
                continue
            obs_date = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
            if obs_date < since or not _is_valid_grade_price(std_grade, px):
                continue
            records.append(
                _make_record(
                    obs_date=obs_date,
                    port_code=port_code,
                    port_name=port_name,
                    grade=std_grade,
                    price_usd=px,
                    source="ShipAndBunker_PORT_CHART",
                )
            )
    return records


def parse_bfp_port_html(
    html: str,
    port_code: str,
    port_name: str,
    include_weekly: bool = True,
) -> List[dict]:
    """
    Parses a BunkerFuelPrices.com port page for:
    1) Current dated spot table (`Grade | USD / MT | Updated`)
    2) 12-13 week historical weekly table (`Week of | ...`) when `include_weekly=True`.
    """
    soup = BeautifulSoup(html, "lxml")
    records: List[dict] = []

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        header = [c.get_text(" ", strip=True) for c in rows[0].find_all(["th", "td"])]

        # 1. Spot table: Grade | USD / MT | Updated
        if len(header) >= 3 and header[0] == "Grade" and "USD" in header[1]:
            for tr in rows[1:]:
                cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
                if len(cells) < 3:
                    continue
                std_grade = normalize_grade(cells[0])
                px = _parse_float(cells[1])
                m_dt = re.search(r"(\d{4}-\d{2}-\d{2})", cells[2])
                if not m_dt or not _is_valid_grade_price(std_grade, px):
                    continue
                records.append(
                    _make_record(
                        obs_date=m_dt.group(1),
                        port_code=port_code,
                        port_name=port_name,
                        grade=std_grade,
                        price_usd=px,
                        source="BunkerFuelPrices_Spot",
                    )
                )

        # 2. Weekly table: Week of | VLSFO | HSFO | MGO
        elif include_weekly and header and header[0] == "Week of":
            col_grades = [normalize_grade(h) for h in header[1:]]
            for tr in rows[1:]:
                cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
                if not cells or not re.match(r"^\d{4}-\d{2}-\d{2}$", cells[0]):
                    continue
                obs_date = cells[0]
                for idx, std_grade in enumerate(col_grades, start=1):
                    if idx >= len(cells):
                        break
                    px = _parse_float(cells[idx])
                    if _is_valid_grade_price(std_grade, px):
                        records.append(
                            _make_record(
                                obs_date=obs_date,
                                port_code=port_code,
                                port_name=port_name,
                                grade=std_grade,
                                price_usd=px,
                                source="BunkerFuelPrices_Weekly",
                            )
                        )
    return records


def _parse_bulugo_date(html: str) -> Optional[str]:
    m = re.search(r"Updated:\s*(?:<!--\s*-->)?\s*(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})", html)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%d %b %Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def parse_bulugo_port_html(html: str, port_code: str, port_name: str) -> List[dict]:
    """Parses a Bulugo port page (`Fuel Type | Price (USD/MT) | Low | High | Quote`) with exact date."""
    obs_date = _parse_bulugo_date(html)
    if not obs_date:
        return []

    soup = BeautifulSoup(html, "lxml")
    by_grade: Dict[str, dict] = {}
    has_hsfo = False

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        header = [c.get_text(" ", strip=True) for c in rows[0].find_all(["th", "td"])]
        if not header or "Fuel Type" not in header[0]:
            continue
        for tr in rows[1:]:
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
            if len(cells) < 2:
                continue
            raw_grade = cells[0].strip().upper()
            std_grade = normalize_grade(raw_grade)
            px = _parse_float(cells[1])
            if not _is_valid_grade_price(std_grade, px):
                continue
            low_val = _parse_float(cells[2]) if len(cells) >= 3 else None
            high_val = _parse_float(cells[3]) if len(cells) >= 4 else None
            if low_val is not None and not _is_valid_grade_price(std_grade, low_val):
                low_val = None
            if high_val is not None and not _is_valid_grade_price(std_grade, high_val):
                high_val = None

            # Prefer explicit HSFO over legacy IFO380 when both map to IFO380
            if raw_grade == "HSFO":
                has_hsfo = True
            elif raw_grade == "IFO380" and has_hsfo:
                continue

            by_grade[std_grade] = _make_record(
                obs_date=obs_date,
                port_code=port_code,
                port_name=port_name,
                grade=std_grade,
                price_usd=px,
                source="Bulugo",
                low_usd=low_val,
                high_usd=high_val,
            )
    return list(by_grade.values())


def _parse_mabux_date(date_text: str, ref_date: Optional[datetime] = None) -> Optional[str]:
    m = re.search(r"([A-Za-z]{3})\s+(\d{1,2})", date_text or "")
    if not m:
        return None
    now = ref_date or datetime.now(timezone.utc)
    try:
        parsed = datetime.strptime(f"{m.group(1)} {m.group(2)} {now.year}", "%b %d %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    if parsed > now + timedelta(days=2):
        parsed = parsed.replace(year=now.year - 1)
    return parsed.strftime("%Y-%m-%d")


def parse_mabux_region_html(
    html: str,
    code_to_name: Optional[Dict[str, str]] = None,
    ref_date: Optional[datetime] = None,
) -> List[dict]:
    """
    Parses a public MABUX `/price-indications/<id>` table using dynamic `<thead>`
    column mapping and skips all `Register to view indications` rows.
    """
    name_map = code_to_name or {}
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", class_="portTable")
    if not table:
        return []

    thead = table.find("thead")
    if not thead:
        return []
    # First <th colspan="2">Port</th> spans cols 0 (name) and 1 (delivery term)
    col_grades: Dict[int, str] = {}
    date_col_idx: Optional[int] = None
    col_cursor = 0
    for th in thead.find_all("th"):
        colspan = int(th.get("colspan") or 1)
        label = th.get_text(" ", strip=True).upper()
        if label in MABUX_GRADE_HEADERS:
            col_grades[col_cursor] = MABUX_GRADE_HEADERS[label]
        elif label == "DATE":
            date_col_idx = col_cursor
        col_cursor += colspan

    if not col_grades or date_col_idx is None:
        return []

    records: List[dict] = []
    for tr in table.find_all("tr", class_="market"):
        cells = tr.find_all("td")
        if len(cells) < 4:
            continue
        # Masked rows use a `<td colspan="6">Register to view indications</td>`
        row_text = tr.get_text(" ", strip=True)
        if "Register to view" in row_text:
            continue

        raw_port = cells[0].find("a", class_="portName")
        port_label = raw_port.get_text(" ", strip=True) if raw_port else cells[0].get_text(" ", strip=True)
        clean_port = re.sub(r"\s*\(\s*[A-Z]{2}\s*\).*$", "", port_label).strip().lower().replace(".", "")
        port_code = MABUX_PORT_CODES.get(clean_port)
        if not port_code:
            continue
        port_name = name_map.get(port_code, clean_port.title())

        delivery = cells[1].get_text(" ", strip=True) or "Prompt"
        if date_col_idx >= len(cells):
            continue
        obs_date = _parse_mabux_date(cells[date_col_idx].get_text(" ", strip=True), ref_date=ref_date)
        if not obs_date:
            continue

        for col_idx, std_grade in col_grades.items():
            if col_idx >= len(cells):
                continue
            px = _parse_float(cells[col_idx].get_text(" ", strip=True))
            if _is_valid_grade_price(std_grade, px):
                records.append(
                    _make_record(
                        obs_date=obs_date,
                        port_code=port_code,
                        port_name=port_name,
                        grade=std_grade,
                        price_usd=px,
                        source="MABUX_Free",
                        delivery_term=delivery,
                    )
                )
    return records


def parse_bulugo_prices_json(
    payload_text: str,
    code_to_name: Optional[Dict[str, str]] = None,
) -> List[dict]:
    """Parses Bulugo's public `/prices.json` payload across verified non-S&B ports."""
    try:
        data = json.loads(payload_text)
    except ValueError:
        return []
    raw_updated = str(data.get("lastUpdated") or "")
    m_dt = re.match(r"^(\d{4}-\d{2}-\d{2})", raw_updated)
    if not m_dt:
        return []
    obs_date = m_dt.group(1)
    names = code_to_name or {}
    records: List[dict] = []

    for entry in data.get("ports") or []:
        if not isinstance(entry, dict):
            continue
        b_name = str(entry.get("name") or "").strip()
        port_code = BULUGO_JSON_NAME_TO_CODE.get(b_name)
        if not port_code or port_code in SB_PORT_CHART_CODES:
            continue
        port_name = names.get(port_code, b_name)
        fuels = entry.get("fuels") or {}
        has_hsfo = "HSFO" in fuels and isinstance(fuels.get("HSFO"), dict)
        by_grade: Dict[str, dict] = {}
        for raw_grade, info in fuels.items():
            if not isinstance(info, dict):
                continue
            rg = str(raw_grade).strip().upper()
            if rg == "IFO380" and has_hsfo:
                continue
            std_grade = normalize_grade(rg)
            px = info.get("price")
            try:
                px_val = float(px) if px is not None else None
            except (TypeError, ValueError):
                px_val = None
            if not _is_valid_grade_price(std_grade, px_val):
                continue
            low_raw, high_raw = info.get("price_min"), info.get("price_max")
            try:
                low_val = float(low_raw) if low_raw is not None else None
            except (TypeError, ValueError):
                low_val = None
            try:
                high_val = float(high_raw) if high_raw is not None else None
            except (TypeError, ValueError):
                high_val = None
            if low_val is not None and not _is_valid_grade_price(std_grade, low_val):
                low_val = None
            if high_val is not None and not _is_valid_grade_price(std_grade, high_val):
                high_val = None
            by_grade[std_grade] = _make_record(
                obs_date=obs_date,
                port_code=port_code,
                port_name=port_name,
                grade=std_grade,
                price_usd=px_val,
                source="Bulugo",
                low_usd=low_val,
                high_usd=high_val,
            )
        records.extend(by_grade.values())
    return records


def parse_cpc_taiwan_xml(
    xml_text: str,
    code_to_name: Optional[Dict[str, str]] = None,
) -> List[dict]:
    """
    Parses CPC Corporation, Taiwan's official Open Data XML (`dataset 25578`)
    for Kaohsiung, Taichung, Keelung, Hualien, and Suao USD/MT list prices.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    names = code_to_name or {}
    records: List[dict] = []
    for tbl in root.findall(".//Table"):
        fields = {child.tag: (child.text or "").strip() for child in tbl}
        if fields.get("Unit") != "USD/MT":
            continue
        raw_port = fields.get("Port", "").lower().strip()
        port_codes = CPC_PORT_MAP.get(raw_port)
        if not port_codes:
            continue
        std_grade = CPC_GRADE_MAP.get(fields.get("GradeOfFuel", ""))
        if not std_grade:
            continue
        raw_date = fields.get("牌價生效日期", "")
        if not re.match(r"^\d{8}$", raw_date):
            continue
        obs_date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
        px = _parse_float(fields.get("Spot", ""))
        if not _is_valid_grade_price(std_grade, px):
            continue
        for code in port_codes:
            if code in SB_PORT_CHART_CODES:
                continue
            records.append(
                _make_record(
                    obs_date=obs_date,
                    port_code=code,
                    port_name=names.get(code, raw_port.title()),
                    grade=std_grade,
                    price_usd=px,
                    source="CPC_Taiwan_XML",
                )
            )
    return records


def parse_oilmonster_region_html(
    html: str,
    code_to_name: Optional[Dict[str, str]] = None,
    min_date: str = "2026-10-24",
) -> List[dict]:
    """Parses OilMonster regional price tables for recent real dated observations."""
    soup = BeautifulSoup(html, "lxml")
    names = code_to_name or {}
    records: List[dict] = []
    grade_tail_re = re.compile(
        r"\s+(LSMGO\s*0\.1%|MGO\s*0\.1%|ULSFO\s*0\.1%|IFO\s*380|IFO\s*180|VLSFO|HSFO|MGO)$",
        re.IGNORECASE,
    )

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        header = [c.get_text(" ", strip=True) for c in rows[0].find_all(["th", "td"])]
        if len(header) < 6 or header[1] != "Price":
            continue
        for tr in rows[1:]:
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
            if len(cells) < 6:
                continue
            label = cells[0]
            m_grade = grade_tail_re.search(label)
            if not m_grade:
                continue
            raw_grade = m_grade.group(1).upper().replace("0.1%", "").strip()
            std_grade = normalize_grade(raw_grade)
            port_key = label[:m_grade.start()].strip().lower()
            port_code = OILMONSTER_PORT_CODES.get(port_key)
            if not port_code or port_code in SB_PORT_CHART_CODES:
                continue
            m_dt = re.search(r"(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})", cells[5])
            if not m_dt:
                continue
            try:
                obs_date = datetime.strptime(m_dt.group(1), "%d %b %Y").strftime("%Y-%m-%d")
            except ValueError:
                continue
            if obs_date < min_date:
                continue
            px = _parse_float(cells[1])
            if not _is_valid_grade_price(std_grade, px):
                continue
            records.append(
                _make_record(
                    obs_date=obs_date,
                    port_code=port_code,
                    port_name=names.get(port_code, port_key.title()),
                    grade=std_grade,
                    price_usd=px,
                    source="OilMonster",
                )
            )
    return records


def parse_bfp_market_digest_html(
    html: str,
    code_to_name: Optional[Dict[str, str]] = None,
) -> List[dict]:
    """Parses a BunkerFuelPrices `/bunker-market/...` daily digest table."""
    soup = BeautifulSoup(html, "lxml")
    names = code_to_name or {}
    records: List[dict] = []
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        header = [c.get_text(" ", strip=True) for c in rows[0].find_all(["th", "td"])]
        if header[:4] != ["Port", "Grade", "USD / MT", "Updated"]:
            continue
        for tr in rows[1:]:
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
            if len(cells) < 4:
                continue
            port_code = BFP_DIGEST_PORT_CODES.get(cells[0])
            if not port_code or port_code in SB_PORT_CHART_CODES:
                continue
            std_grade = normalize_grade(cells[1])
            px = _parse_float(cells[2])
            m_dt = re.search(r"(\d{4}-\d{2}-\d{2})", cells[3])
            if not m_dt or not _is_valid_grade_price(std_grade, px):
                continue
            records.append(
                _make_record(
                    obs_date=m_dt.group(1),
                    port_code=port_code,
                    port_name=names.get(port_code, cells[0]),
                    grade=std_grade,
                    price_usd=px,
                    source="BunkerFuelPrices_Digest",
                )
            )
    return records


def parse_bfp_estimate_html(
    html: str,
    port_code: str,
    port_name: str,
) -> List[dict]:
    """
    Parses a BunkerFuelPrices distance-weighted estimate card when a port has no
    direct observed price (`Estimated · <GRADE> · not observed ... $lo–$hi /MT`).
    Midpoint is recorded under `source="BunkerFuelPrices_Estimate"` with `low_usd`
    and `high_usd` preserved; `observation_date` is the newest date from the
    nearest-ports reference table on the page.
    """
    soup = BeautifulSoup(html, "lxml")
    txt = soup.get_text(" ", strip=True)
    m_est = re.search(
        r"Estimated\s*·\s*([A-Z0-9]+)\s*·\s*not observed[^\$]{0,80}\$\s*([\d,]+(?:\.\d+)?)"
        r"(?:\s*[–-]\s*\$\s*([\d,]+(?:\.\d+)?))?\s*/\s*MT",
        txt,
    )
    if not m_est:
        return []
    std_grade = normalize_grade(m_est.group(1))
    lo = float(m_est.group(2).replace(",", ""))
    hi = float(m_est.group(3).replace(",", "")) if m_est.group(3) else lo
    if lo > hi:
        lo, hi = hi, lo
    px = round((lo + hi) / 2.0, 2)
    if not _is_valid_grade_price(std_grade, px):
        return []
    if not _is_valid_grade_price(std_grade, lo):
        lo = px
    if not _is_valid_grade_price(std_grade, hi):
        hi = px

    # Derive observation date strictly from the nearest-ports table dates on page
    table_dates: List[str] = []
    for table in soup.find_all("table"):
        headers = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        if any("Distance" in h or "Updated" in h for h in headers):
            for m_dt in re.finditer(r"\b(20\d{2}-\d{2}-\d{2})\b", table.get_text(" ", strip=True)):
                table_dates.append(m_dt.group(1))
    if not table_dates:
        return []
    obs_date = max(table_dates)

    return [
        _make_record(
            obs_date=obs_date,
            port_code=port_code,
            port_name=port_name,
            grade=std_grade,
            price_usd=px,
            source="BunkerFuelPrices_Estimate",
            delivery_term="Estimated",
            low_usd=lo,
            high_usd=hi,
        )
    ]


def fetch_shipandbunker_port_charts(
    since: str = "2021-12-01",
    code_to_name: Optional[Dict[str, str]] = None,
    pause_s: float = 0.5,
) -> List[dict]:
    """Fetches daily histories from all 18 public Ship & Bunker PORT_CHART pages."""
    names = code_to_name or load_port_names()
    session = requests.Session()
    all_records: List[dict] = []
    for path, (code, fallback_name) in SB_PORT_CHART_PAGES.items():
        if pause_s > 0:
            time.sleep(pause_s)
        html = _http_get(SITE_SB + path, session=session)
        if not html:
            continue
        pname = names.get(code, fallback_name)
        recs = parse_sb_port_chart_html(html, code, pname, since=since)
        logger.info("S&B PORT_CHART %s (%s): %d records since %s", code, pname, len(recs), since)
        all_records.extend(recs)
    return all_records


def fetch_bunkerfuelprices(
    include_weekly: bool = True,
    code_to_name: Optional[Dict[str, str]] = None,
    max_workers: int = 6,
) -> List[dict]:
    """Fetches spot + optional 12-13w weekly history tables across all 65 verified BFP ports."""
    names = code_to_name or load_port_names()
    session = requests.Session()

    def _one(item: Tuple[str, str]) -> List[dict]:
        code, slug = item
        html = _http_get(f"{SITE_BFP}/bunker-prices/{slug}", session=session)
        if not html:
            return []
        return parse_bfp_port_html(html, code, names.get(code, code), include_weekly=include_weekly)

    all_records: List[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        for recs in pool.map(_one, BFP_PORT_SLUGS.items()):
            all_records.extend(recs)
    logger.info("BunkerFuelPrices total records parsed: %d (include_weekly=%s)", len(all_records), include_weekly)
    return all_records


def fetch_bulugo(
    code_to_name: Optional[Dict[str, str]] = None,
    max_workers: int = 6,
) -> List[dict]:
    """Fetches Bulugo `/prices.json` (with HTML port fallback if JSON is unavailable)."""
    names = code_to_name or load_port_names()
    session = requests.Session()
    json_text = _http_get(f"{SITE_BULUGO}/prices.json", session=session)
    if json_text:
        recs = parse_bulugo_prices_json(json_text, code_to_name=names)
        if recs:
            logger.info("Bulugo /prices.json total records parsed: %d", len(recs))
            return recs

    def _one(item: Tuple[str, str]) -> List[dict]:
        code, slug = item
        html = _http_get(f"{SITE_BULUGO}/bunker-prices/{slug}", session=session)
        if not html:
            return []
        return parse_bulugo_port_html(html, code, names.get(code, code))

    all_records: List[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        for recs in pool.map(_one, BULUGO_PORT_SLUGS.items()):
            all_records.extend(recs)
    logger.info("Bulugo HTML fallback total records parsed: %d", len(all_records))
    return all_records


def fetch_cpc_taiwan(code_to_name: Optional[Dict[str, str]] = None) -> List[dict]:
    """Fetches Taiwan official marine fuel list prices via CPC Open Data XML API."""
    names = code_to_name or load_port_names()
    xml_text = _http_get(CPC_TAIWAN_XML_URL, timeout=25)
    if not xml_text:
        return []
    recs = parse_cpc_taiwan_xml(xml_text, code_to_name=names)
    logger.info("CPC Taiwan XML total records parsed: %d", len(recs))
    return recs


def fetch_oilmonster(
    code_to_name: Optional[Dict[str, str]] = None,
    min_date: str = "2026-10-24",
) -> List[dict]:
    """Fetches OilMonster regional bunker price tables."""
    names = code_to_name or load_port_names()
    session = requests.Session()
    all_records: List[dict] = []
    for path in OILMONSTER_REGION_PATHS:
        html = _http_get(SITE_OILMONSTER + path, session=session, timeout=25)
        if not html:
            continue
        all_records.extend(parse_oilmonster_region_html(html, code_to_name=names, min_date=min_date))
        time.sleep(0.25)
    logger.info("OilMonster total records parsed (>= %s): %d", min_date, len(all_records))
    return all_records


def fetch_bfp_market_digests(
    code_to_name: Optional[Dict[str, str]] = None,
    limit: Optional[int] = None,
    max_workers: int = 6,
) -> List[dict]:
    """Fetches daily spot tables from BunkerFuelPrices `/bunker-market/` digests."""
    names = code_to_name or load_port_names()
    session = requests.Session()
    sm_xml = _http_get(f"{SITE_BFP}/sitemaps/market.xml", session=session)
    if not sm_xml:
        return []
    urls = [
        u for u in re.findall(r"<loc>([^<]+)</loc>", sm_xml)
        if u.startswith(f"{SITE_BFP}/bunker-market/")
    ]
    if limit is not None and limit > 0:
        urls = urls[:limit]

    def _one(url: str) -> List[dict]:
        html = _http_get(url, session=session)
        return parse_bfp_market_digest_html(html, code_to_name=names) if html else []

    all_records: List[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        for recs in pool.map(_one, urls):
            all_records.extend(recs)
    logger.info("BunkerFuelPrices daily digests parsed (%d pages): %d records", len(urls), len(all_records))
    return all_records


def fetch_bfp_estimates(
    code_to_name: Optional[Dict[str, str]] = None,
    max_workers: int = 8,
) -> List[dict]:
    """Fetches distance-weighted VLSFO estimate ranges for unquoted BFP ports."""
    names = code_to_name or load_port_names()
    session = requests.Session()

    def _one(item: Tuple[str, str]) -> List[dict]:
        code, slug = item
        if code in SB_PORT_CHART_CODES:
            return []
        html = _http_get(f"{SITE_BFP}/bunker-prices/{slug}", session=session)
        if not html:
            return []
        return parse_bfp_estimate_html(html, code, names.get(code, code))

    all_records: List[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        for recs in pool.map(_one, BFP_ESTIMATE_PORT_SLUGS.items()):
            all_records.extend(recs)
    logger.info("BunkerFuelPrices estimates total records parsed: %d", len(all_records))
    return all_records


def fetch_mabux_free(code_to_name: Optional[Dict[str, str]] = None) -> List[dict]:
    """Fetches public unmasked port indications across MABUX `/price-indications/1..7`."""
    names = code_to_name or load_port_names()
    session = requests.Session()
    all_records: List[dict] = []
    for region_id in range(1, 8):
        html = _http_get(f"{SITE_MABUX}/price-indications/{region_id}", session=session)
        if not html:
            continue
        recs = parse_mabux_region_html(html, code_to_name=names)
        all_records.extend(recs)
        time.sleep(0.3)
    logger.info("MABUX free sample total records parsed: %d", len(all_records))
    return all_records


def drop_implausible_vlsfo(records: List[dict]) -> List[dict]:
    """Drop aggregator VLSFO quotes at or below the same port's same-day IFO380.

    VLSFO is a refined 0.5% S fuel and trades above 3.5% HSFO; BunkerFuelPrices marks such rows UNVERIFIED
    on its own site (Tallinn VLSFO 493 = IFO380 493 on Bulugo, 2026-12-08). A VLSFO/MGO ratio test was
    tried and rejected: high-MGO ports (Durban MGO 2,301, Baltic ~1,400) tripped it on real quotes.
    Ship & Bunker rows are never dropped. Other grades are kept.
    """
    day = {}
    for r in records:
        day.setdefault((r["port_code"], r["observation_date"]), {}).setdefault(r["grade"], r["price_usd"])
    kept = []
    for r in records:
        if r["grade"] == "VLSFO" and not str(r.get("source", "")).startswith("ShipAndBunker"):
            g = day[(r["port_code"], r["observation_date"])]
            hsfo = g.get("IFO380")
            if hsfo and r["price_usd"] <= hsfo:
                logger.warning("dropping implausible VLSFO %s %s %s from %s (IFO380 %s)",
                               r["port_name"], r["observation_date"], r["price_usd"], r["source"], hsfo)
                continue
        kept.append(r)
    return kept


def fetch_all_free_bunker_sources(
    sb_since: str = "2026-10-01",
    include_bfp_weekly: bool = True,
    bfp_digest_limit: Optional[int] = 5,
) -> List[dict]:
    """
    Runs all verified public sources and returns combined normalized records.
    Precedence is enforced by `IncrementalBunkerStore.ingest_records`:
      Ship & Bunker PORT_CHART > CPC_Taiwan_XML > BunkerFuelPrices_Spot >
      BunkerFuelPrices_Digest > Bulugo > OilMonster > MABUX_Free >
      BunkerFuelPrices_Weekly > BunkerFuelPrices_Estimate.
    """
    code_to_name = load_port_names()
    records: List[dict] = []
    records.extend(fetch_bfp_estimates(code_to_name=code_to_name))
    records.extend(fetch_mabux_free(code_to_name=code_to_name))
    records.extend(fetch_oilmonster(code_to_name=code_to_name))
    records.extend(fetch_bulugo(code_to_name=code_to_name))
    records.extend(fetch_bunkerfuelprices(include_weekly=include_bfp_weekly, code_to_name=code_to_name))
    records.extend(fetch_bfp_market_digests(code_to_name=code_to_name, limit=bfp_digest_limit))
    records.extend(fetch_cpc_taiwan(code_to_name=code_to_name))
    records.extend(fetch_shipandbunker_port_charts(since=sb_since, code_to_name=code_to_name))
    return drop_implausible_vlsfo(records)
