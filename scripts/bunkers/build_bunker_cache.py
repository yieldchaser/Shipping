#!/usr/bin/env python3
"""
Bunker Data Frontend Cache Generator
Aggregates and compiles 482k records across 221 ports, 12M forward curves,
physical sales volumes, and scrubber spreads into high-speed frontend JSON.
"""

import json
import os
import re
import sys
from datetime import datetime, timezone

import pandas as pd
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if not os.path.exists(os.path.join(ROOT, 'data')):
    # fallback to current working directory if data exists
    if os.path.exists('data'):
        ROOT = os.path.abspath('.')
    else:
        ROOT = r'C:\Users\Dell\Github\Shipping'

MASTER_CSV = os.path.join(ROOT, 'data', 'bunkers', 'bunker_master_historical.csv')
DAILY_CSV = os.path.join(ROOT, 'data', 'bunkers', 'bunker_prices_daily.csv')
BIX_CSV = os.path.join(ROOT, 'data', 'bunkers', 'bunker_bix_macro_benchmarks.csv')
# Append/merge BIX archive (grows daily; the flat BIX_CSV only ever holds the
# ~10 trailing obs days the source pages publish).
BIX_HISTORY_CSV = os.path.join(ROOT, 'data', 'bunkers', 'bix_history.csv')
FWD_CSV = os.path.join(ROOT, 'data', 'bunkers', 'bunker_forward_curves_12m.csv')
VOL_CSV = os.path.join(ROOT, 'data', 'bunkers', 'bunker_physical_sales_volumes.csv')
OUT_JSON = os.path.join(ROOT, 'data', 'bunkers', 'bunker_frontend_summary.json')
# Written (not read) by this builder: the live scrubber table for the question router.
SPREAD_CSV = os.path.join(ROOT, 'data', 'derived', 'bunker_fuel_spreads.csv')

# Reference Coordinates for Global Bunkering Hubs & Supply Ports
PORT_COORDS = {
    'Singapore': {'lat': 1.28, 'lon': 103.85, 'region': 'APAC', 'country': 'Singapore'},
    'Rotterdam': {'lat': 51.92, 'lon': 4.47, 'region': 'EMEA', 'country': 'Netherlands'},
    'Fujairah': {'lat': 25.13, 'lon': 56.34, 'region': 'EMEA', 'country': 'UAE'},
    'Houston': {'lat': 29.74, 'lon': -95.27, 'region': 'Americas', 'country': 'United States'},
    'Santos': {'lat': -23.96, 'lon': -46.33, 'region': 'Americas', 'country': 'Brazil'},
    'Gibraltar': {'lat': 36.14, 'lon': -5.35, 'region': 'EMEA', 'country': 'Gibraltar'},
    'Algeciras': {'lat': 36.13, 'lon': -5.45, 'region': 'EMEA', 'country': 'Spain'},
    'Zhoushan': {'lat': 29.98, 'lon': 122.20, 'region': 'APAC', 'country': 'China'},
    'Busan': {'lat': 35.10, 'lon': 129.04, 'region': 'APAC', 'country': 'Korea'},
    'Hong Kong': {'lat': 22.32, 'lon': 114.17, 'region': 'APAC', 'country': 'Hong Kong'},
    'Kaohsiung': {'lat': 22.62, 'lon': 120.28, 'region': 'APAC', 'country': 'Taiwan'},
    'Tokyo': {'lat': 35.65, 'lon': 139.75, 'region': 'APAC', 'country': 'Japan'},
    'Yokohama': {'lat': 35.45, 'lon': 139.65, 'region': 'APAC', 'country': 'Japan'},
    'Shanghai': {'lat': 31.23, 'lon': 121.47, 'region': 'APAC', 'country': 'China'},
    'Ningbo': {'lat': 29.87, 'lon': 121.55, 'region': 'APAC', 'country': 'China'},
    'Qingdao': {'lat': 36.08, 'lon': 120.32, 'region': 'APAC', 'country': 'China'},
    'Panama Canal': {'lat': 8.95, 'lon': -79.56, 'region': 'Americas', 'country': 'Panama'},
    'Balboa, Panama': {'lat': 8.95, 'lon': -79.56, 'region': 'Americas', 'country': 'Panama'},
    'Cristobal': {'lat': 9.35, 'lon': -79.90, 'region': 'Americas', 'country': 'Panama'},
    'New York': {'lat': 40.71, 'lon': -74.00, 'region': 'Americas', 'country': 'United States'},
    'Los Angeles': {'lat': 33.74, 'lon': -118.27, 'region': 'Americas', 'country': 'United States'},
    'New Orleans': {'lat': 29.95, 'lon': -90.07, 'region': 'Americas', 'country': 'United States'},
    'Corpus Christi': {'lat': 27.81, 'lon': -97.39, 'region': 'Americas', 'country': 'United States'},
    'Las Palmas': {'lat': 28.14, 'lon': -15.42, 'region': 'EMEA', 'country': 'Spain'},
    'Piraeus': {'lat': 37.94, 'lon': 23.64, 'region': 'EMEA', 'country': 'Greece'},
    'Malta': {'lat': 35.89, 'lon': 14.51, 'region': 'EMEA', 'country': 'Malta'},
    'Antwerp': {'lat': 51.22, 'lon': 4.40, 'region': 'EMEA', 'country': 'Belgium'},
    'Hamburg': {'lat': 53.55, 'lon': 9.99, 'region': 'EMEA', 'country': 'Germany'},
    'Durban': {'lat': -29.86, 'lon': 31.02, 'region': 'EMEA', 'country': 'South Africa'},
    'Cape Town': {'lat': -33.92, 'lon': 18.42, 'region': 'EMEA', 'country': 'South Africa'},
    'Port Hedland': {'lat': -20.31, 'lon': 118.57, 'region': 'APAC', 'country': 'Australia'},
    'Kamsar': {'lat': 10.66, 'lon': -14.61, 'region': 'EMEA', 'country': 'Guinea'},
    'Lome': {'lat': 6.13, 'lon': 1.28, 'region': 'EMEA', 'country': 'Togo'},
    'Bonny': {'lat': 4.45, 'lon': 7.16, 'region': 'EMEA', 'country': 'Nigeria'},
    'Sikka': {'lat': 22.43, 'lon': 69.84, 'region': 'APAC', 'country': 'India'},
    'Ras Tanura': {'lat': 26.65, 'lon': 50.16, 'region': 'EMEA', 'country': 'Saudi Arabia'},
    'Yanbu': {'lat': 24.09, 'lon': 38.06, 'region': 'EMEA', 'country': 'Saudi Arabia'},
    'Jeddah': {'lat': 21.49, 'lon': 39.19, 'region': 'EMEA', 'country': 'Saudi Arabia'},
    'Suez Canal': {'lat': 29.97, 'lon': 32.56, 'region': 'EMEA', 'country': 'Egypt'},
    'Port Said': {'lat': 31.26, 'lon': 32.30, 'region': 'EMEA', 'country': 'Egypt'},
    'Skagen': {'lat': 57.72, 'lon': 10.58, 'region': 'EMEA', 'country': 'Denmark'},
    'St Petersburg': {'lat': 59.93, 'lon': 30.31, 'region': 'EMEA', 'country': 'Russian Federation'},
    'Novorossiysk': {'lat': 44.72, 'lon': 37.77, 'region': 'EMEA', 'country': 'Russian Federation'},
    'Primorsk': {'lat': 60.36, 'lon': 28.61, 'region': 'EMEA', 'country': 'Russian Federation'},
    'Charleston': {'lat': 32.78, 'lon': -79.93, 'region': 'Americas', 'country': 'United States'},
    'Savannah': {'lat': 32.08, 'lon': -81.09, 'region': 'Americas', 'country': 'United States'},
    'Norfolk': {'lat': 36.85, 'lon': -76.29, 'region': 'Americas', 'country': 'United States'},
    'Vancouver': {'lat': 49.28, 'lon': -123.12, 'region': 'Americas', 'country': 'Canada'},
    'Montreal': {'lat': 45.50, 'lon': -73.56, 'region': 'Americas', 'country': 'Canada'},
    'Rio de Janeiro': {'lat': -22.90, 'lon': -43.17, 'region': 'Americas', 'country': 'Brazil'},
    'Buenos Aires': {'lat': -34.60, 'lon': -58.38, 'region': 'Americas', 'country': 'Argentina'},
    'Valparaiso': {'lat': -33.04, 'lon': -71.62, 'region': 'Americas', 'country': 'Chile'},
    'Callao': {'lat': -12.06, 'lon': -77.15, 'region': 'Americas', 'country': 'Peru'},
    'Cartagena': {'lat': 10.40, 'lon': -75.50, 'region': 'Americas', 'country': 'Colombia'},
    'Kingston': {'lat': 17.98, 'lon': -76.80, 'region': 'Americas', 'country': 'Jamaica'},
    'Colombo': {'lat': 6.93, 'lon': 79.84, 'region': 'APAC', 'country': 'Sri Lanka'},
    'Port Louis': {'lat': -20.16, 'lon': 57.50, 'region': 'EMEA', 'country': 'Mauritius'},
    'Mombasa': {'lat': -4.05, 'lon': 39.66, 'region': 'EMEA', 'country': 'Kenya'},
    'Dar es Salaam': {'lat': -6.82, 'lon': 39.29, 'region': 'EMEA', 'country': 'Tanzania'},
    'Djibouti': {'lat': 11.59, 'lon': 43.15, 'region': 'EMEA', 'country': 'Djibouti'},
    'Salalah': {'lat': 16.94, 'lon': 54.00, 'region': 'EMEA', 'country': 'Oman'},
    'Sohar': {'lat': 24.36, 'lon': 56.73, 'region': 'EMEA', 'country': 'Oman'},
    'Port Klang': {'lat': 3.00, 'lon': 101.40, 'region': 'APAC', 'country': 'Malaysia'},
    'Tanjung Pelepas': {'lat': 1.37, 'lon': 103.55, 'region': 'APAC', 'country': 'Malaysia'},
    'Jakarta': {'lat': -6.10, 'lon': 106.88, 'region': 'APAC', 'country': 'Indonesia'},
    'Manila': {'lat': 14.58, 'lon': 120.97, 'region': 'APAC', 'country': 'Philippines'},
    'Bangkok': {'lat': 13.70, 'lon': 100.58, 'region': 'APAC', 'country': 'Thailand'},
    'Ho Chi Minh City': {'lat': 10.76, 'lon': 106.70, 'region': 'APAC', 'country': 'Vietnam'},
    'Ulsan': {'lat': 35.50, 'lon': 129.38, 'region': 'APAC', 'country': 'Korea'},
    'Gwangyang': {'lat': 34.91, 'lon': 127.70, 'region': 'APAC', 'country': 'Korea'},
    'Incheon': {'lat': 37.46, 'lon': 126.62, 'region': 'APAC', 'country': 'Korea'},
    'Sydney': {'lat': -33.86, 'lon': 151.21, 'region': 'APAC', 'country': 'Australia'},
    'Melbourne': {'lat': -37.81, 'lon': 144.96, 'region': 'APAC', 'country': 'Australia'},
    'Auckland': {'lat': -36.85, 'lon': 174.76, 'region': 'APAC', 'country': 'New Zealand'},
    'Khor Fakkan': {'lat': 25.34, 'lon': 56.36, 'region': 'EMEA', 'country': 'UAE'},
    'Dammam': {'lat': 26.43, 'lon': 50.10, 'region': 'EMEA', 'country': 'Saudi Arabia'},
    'Mina Al Ahmadi': {'lat': 29.07, 'lon': 48.15, 'region': 'EMEA', 'country': 'Kuwait'},
    'Ras Laffan': {'lat': 25.92, 'lon': 51.53, 'region': 'EMEA', 'country': 'Qatar'},
    'Baku': {'lat': 40.38, 'lon': 49.85, 'region': 'EMEA', 'country': 'Azerbaijan'},
    'Istanbul': {'lat': 41.01, 'lon': 28.97, 'region': 'EMEA', 'country': 'Turkey'},
    'Genova': {'lat': 44.41, 'lon': 8.93, 'region': 'EMEA', 'country': 'Italy'},
    'Marseille': {'lat': 43.30, 'lon': 5.37, 'region': 'EMEA', 'country': 'France'},
    'Barcelona': {'lat': 41.38, 'lon': 2.17, 'region': 'EMEA', 'country': 'Spain'},
    'Valencia': {'lat': 39.46, 'lon': -0.37, 'region': 'EMEA', 'country': 'Spain'},
    'Le Havre': {'lat': 49.49, 'lon': 0.11, 'region': 'EMEA', 'country': 'France'},
    'London': {'lat': 51.50, 'lon': -0.12, 'region': 'EMEA', 'country': 'United Kingdom'},
    'Southampton': {'lat': 50.90, 'lon': -1.40, 'region': 'EMEA', 'country': 'United Kingdom'},
    'Gothenburg': {'lat': 57.70, 'lon': 11.97, 'region': 'EMEA', 'country': 'Sweden'},
    'Oslo': {'lat': 59.91, 'lon': 10.75, 'region': 'EMEA', 'country': 'Norway'},
    'Bergen': {'lat': 60.39, 'lon': 5.32, 'region': 'EMEA', 'country': 'Norway'},
    'Gdansk': {'lat': 54.35, 'lon': 18.65, 'region': 'EMEA', 'country': 'Poland'},
    'Riga': {'lat': 56.95, 'lon': 24.10, 'region': 'EMEA', 'country': 'Latvia'},
    'Tallinn': {'lat': 59.44, 'lon': 24.75, 'region': 'EMEA', 'country': 'Estonia'},
    'Helsinki': {'lat': 60.17, 'lon': 24.94, 'region': 'EMEA', 'country': 'Finland'}
}

PORTWATCH_MASTER = os.path.join(ROOT, 'data', 'geospatial', 'portwatch_ports_master.csv')
SIGNAL_PORTS = os.path.join(ROOT, 'data', 'geospatial', 'signal_distance_ports.json')

# Ship & Bunker names that differ from the port registries. Each value is the
# exact registry name (Signal Ocean port list) the bunker port sits at.
GEO_ALIASES = {
    'Cristobal, Panama': ('Cristobal', 'Panama'),
    'Flushing': ('Flushing', 'Netherlands'),
    'Hong Kong': ('Hong Kong', 'Hong Kong'),
    'Kavkaz OPL': ('Kavkaz', 'Russian Federation'),
    'Kolkata': ('Kolkata (Calcutta)', 'India'),
    'Mindelo (Cape Verde)': ('Mindelo Bulk Terminal', 'Cabo Verde'),
    'St Eustatius': ('St Eustatius', 'Bonaire, Sint Eustatius and Saba'),
    'Taizhou': ('Taizhou (Zhejiang)', 'China'),
    'Vostochny Port': ('Vostochny', 'Russian Federation'),
    'Zona Comun': ('Zona Comun Anchorage', 'Argentina'),
}
# ISO2 country codes Ship & Bunker files under EMEA although the registries
# put them in Asia (Middle East, Caspian).
_MIDEAST_ISO2 = {'AE', 'SA', 'OM', 'QA', 'KW', 'BH', 'IQ', 'IR', 'YE', 'JO', 'IL', 'LB', 'SY', 'TR', 'CY',
                 'GE', 'AZ', 'KZ', 'TM'}
_GEO = None


def _norm(s):
    import unicodedata
    return ''.join(c for c in unicodedata.normalize('NFKD', str(s).lower()) if c.isalnum())


def _geo_index():
    """LOCODE and name lookups over PortWatch's port master and Signal's port list."""
    global _GEO
    if _GEO is not None:
        return _GEO
    by_locode, by_name, iso2_country, iso2_continent, sig_by_name = {}, {}, {}, {}, {}
    try:
        pw = pd.read_csv(PORTWATCH_MASTER, usecols=['portname', 'country', 'continent', 'lat', 'lon', 'LOCODE'])
        for r in pw.itertuples(index=False):
            loc = str(r.LOCODE).strip().upper() if isinstance(r.LOCODE, str) else ''
            rec = {'lat': float(r.lat), 'lon': float(r.lon), 'country': r.country, 'continent': r.continent}
            if loc:
                by_locode.setdefault(loc, rec)
                iso2_country.setdefault(loc[:2], r.country)
                iso2_continent.setdefault(loc[:2], r.continent)
            by_name.setdefault((_norm(r.portname), r.country), rec)
    except Exception as e:
        print(f"WARNING: PortWatch port master unavailable ({e})")
    try:
        with open(SIGNAL_PORTS, encoding='utf-8') as f:
            for s in json.load(f):
                key = (_norm(s['portName']), s['countryName'])
                prev = sig_by_name.get(key)
                if prev is None or (s.get('zoomIndex') or 0) > prev['zoom']:
                    sig_by_name[key] = {'lat': float(s['latitude']), 'lon': float(s['longitude']),
                                        'country': s['countryName'], 'zoom': s.get('zoomIndex') or 0}
    except Exception as e:
        print(f"WARNING: Signal port list unavailable ({e})")
    _GEO = (by_locode, by_name, iso2_country, iso2_continent, sig_by_name)
    return _GEO


def _region_for(iso2, continent):
    if continent in ('North America', 'South America'):
        return 'Americas'
    if iso2 in _MIDEAST_ISO2:
        return 'EMEA'
    if continent == 'Asia & Pacific':
        return 'APAC'
    if continent in ('Europe', 'Africa'):
        return 'EMEA'
    return None


def resolve_port_geo(port_name, port_code):
    """Coordinates and region for a Ship & Bunker port, from the port registries.

    Order: the port's UN/LOCODE in PortWatch, then its name within its country
    (PortWatch, then Signal), then GEO_ALIASES. A port none of these find gets
    lat/lon None and is left off the map; it used to be dropped on a regional
    placeholder (40N 10E for all of EMEA), which put Abidjan in Sardinia.
    """
    by_locode, by_name, iso2_country, iso2_continent, sig_by_name = _geo_index()
    code = (port_code or '').strip().upper()
    iso2 = code[:2] if len(code) >= 2 else ''
    country = iso2_country.get(iso2)
    rec = by_locode.get(code)
    if rec is None and country:
        rec = by_name.get((_norm(port_name), country)) or sig_by_name.get((_norm(port_name), country))
    if rec is None and port_name in GEO_ALIASES:
        an, ac = GEO_ALIASES[port_name]
        rec = sig_by_name.get((_norm(an), ac))
    region = _region_for(iso2, (rec or {}).get('continent') or iso2_continent.get(iso2))
    if iso2 == 'RU' and rec and rec['lon'] > 60:
        region = 'APAC'   # Russian Far East (Vostochny, Nakhodka, Vanino)
    hand = PORT_COORDS.get(port_name)
    if rec is None and hand:
        return hand
    if region is None:
        region = (hand or {}).get('region') or guess_region_and_coords(port_name, port_code)['region']
    return {
        'lat': round(rec['lat'], 4) if rec else None,
        'lon': round(rec['lon'], 4) if rec else None,
        'region': region,
        'country': (rec or {}).get('country') or country or iso2,
    }


def guess_region_and_coords(port_name, port_code):
    if port_name in PORT_COORDS:
        return PORT_COORDS[port_name]

    p_clean = (port_name or '').strip().lower()
    if 'americas' in p_clean:
        return {'lat': 25.0, 'lon': -85.0, 'region': 'Americas', 'country': 'Americas'}
    if 'apac' in p_clean:
        return {'lat': 15.0, 'lon': 115.0, 'region': 'APAC', 'country': 'APAC'}
    if 'emea' in p_clean:
        return {'lat': 35.0, 'lon': 15.0, 'region': 'EMEA', 'country': 'EMEA'}
    if 'global' in p_clean:
        return {'lat': 20.0, 'lon': 20.0, 'region': 'Global', 'country': 'Global'}

    # Check by country prefix in code (e.g. US, CN, JP, IT, NO, ES, AU)
    code_clean = (port_code or '').strip().upper()
    prefix = code_clean[:2] if len(code_clean) >= 2 else ''

    apac_countries = ['CN', 'JP', 'KR', 'SG', 'MY', 'ID', 'TH', 'VN', 'PH', 'AU', 'NZ', 'IN', 'TW', 'HK']
    americas_countries = ['US', 'CA', 'BR', 'AR', 'CL', 'PE', 'CO', 'PA', 'JM', 'MX', 'UY', 'EC']

    region = 'EMEA'
    if prefix in apac_countries: region = 'APAC'
    elif prefix in americas_countries: region = 'Americas'

    # Fallback lat/lon around general maritime areas
    lat = 25.0
    lon = 55.0
    if region == 'APAC': lat, lon = 20.0, 115.0
    elif region == 'Americas': lat, lon = 25.0, -85.0
    elif region == 'EMEA': lat, lon = 40.0, 10.0

    return {'lat': lat, 'lon': lon, 'region': region, 'country': prefix}

def sanitize_float(val, default=0.0):
    if val is None or pd.isna(val) or np.isnan(val) or np.isinf(val):
        return default
    return round(float(val), 2)

def build_bunker_summary():
    print("Loading datasets...")
    df_master = pd.read_csv(MASTER_CSV)
    df_daily = pd.read_csv(DAILY_CSV)
    df_bix = pd.read_csv(BIX_CSV)
    df_fwd = pd.read_csv(FWD_CSV)
    df_vol = pd.read_csv(VOL_CSV)

    # 0. BIX history accumulation — the flat BIX CSV is overwritten by the
    # harvester every run and the source pages only publish ~10 trailing obs
    # days, so merge it into the append-only archive BEFORE building the
    # summary. Archive grows daily on every scheduled run; the summary embeds
    # the FULL archive so the UI can render complete history without a new
    # payload. Graceful: a history failure never blocks the flat summary.
    bix_history_payload = None
    try:
        _here = os.path.dirname(os.path.abspath(__file__))
        if _here not in sys.path:
            sys.path.insert(0, _here)
        import build_bix_history as _bbh
        _archive, _stats = _bbh.merge_history(
            history_path=BIX_HISTORY_CSV, seed_path=BIX_CSV, inputs=None)
        _rows_written = _bbh.write_history(_archive, BIX_HISTORY_CSV)
        bix_history_payload = _bbh.build_bix_history_payload(BIX_HISTORY_CSV)
        print(f"BIX history archive: {len(_rows_written)} rows "
              f"({len({r['observation_date'] for r in _rows_written})} obs dates)")
        # Guarantee df_bix contains the freshest trailing observation dates from the archive
        if os.path.exists(BIX_HISTORY_CSV):
            df_hist = pd.read_csv(BIX_HISTORY_CSV)
            if not df_hist.empty and 'observation_date' in df_hist.columns:
                obs_dates = sorted(df_hist['observation_date'].dropna().unique())
                trailing_dates = obs_dates[-10:] if len(obs_dates) >= 10 else obs_dates
                df_bix = df_hist[df_hist['observation_date'].isin(trailing_dates)].sort_values(['observation_date', 'index_code', 'grade']).copy()
    except Exception as e:
        print(f"WARNING: BIX history accumulation skipped ({e})")

    print(f"Master rows: {len(df_master)}, Daily rows: {len(df_daily)}")

    # 1. Overlay latest daily prices from daily_csv where applicable
    # Create latest quotes lookup per port and grade
    latest_rows = df_master.sort_values('observation_date').groupby(['port_name', 'grade']).last().reset_index()

    # Prompt 06 §6.1: Separate regional/global averages and macro benchmarks from physical ports
    NON_PORTS = {
        'Americas Average', 'APAC Average', 'EMEA Average', 
        'Global 4 Ports Average', 'Global 20 Ports Average', 'Global Average Bunker Price',
        'Brent', 'EUA', 'WTI'
    }
    COMPOSITE_NAMES = {
        'Americas Average', 'APAC Average', 'EMEA Average', 
        'Global 4 Ports Average', 'Global 20 Ports Average', 'Global Average Bunker Price'
    }
    # WTI is a crude benchmark Ship & Bunker files beside the ports, not a port.
    MACRO_NAMES = {'Brent', 'EUA', 'WTI'}

    ports_dict = {}
    composites_dict = {}
    macro_dict = {}

    def _init_entry(pname, pcode, obs_date, is_comp=False):
        geo = guess_region_and_coords(pname, pcode) if is_comp else resolve_port_geo(pname, pcode)
        return {
            'name': pname,
            'code': pcode,
            'region': geo['region'],
            'country': geo.get('country', ''),
            'lat': geo['lat'],
            'lon': geo['lon'],
            'latest_date': obs_date,
            'latest_source': '',
            'is_estimate': False,
            'estimate_range': None,
            'vlsfo': None,
            'mgo': None,
            'ifo380': None,
            'hi5_spread': None,
            'bio': None,
            'lng': None,
            'meoh': None,
            'eua': None,
            'change_7d': None,   # None = not enough history; 0.0 is a real flat week
            'spread_vs_singapore': 0.0,
            'is_composite': is_comp,
            'is_outlier': False,
            'outlier_flags': []
        }

    for _, r in latest_rows.iterrows():
        pname = r['port_name']
        grade = str(r['grade']).upper()
        price = sanitize_float(r['price_usd'])
        obs_date = str(r['observation_date'])

        if pname in COMPOSITE_NAMES:
            target = composites_dict
            is_comp = True
        elif pname in MACRO_NAMES:
            target = macro_dict
            is_comp = False
        else:
            target = ports_dict
            is_comp = False

        if pname not in target:
            target[pname] = _init_entry(pname, r['port_code'], obs_date, is_comp)

        p = target[pname]
        src = str(r.get('source', '') or '')
        if obs_date > p['latest_date'] or (
            obs_date == p['latest_date'] and p.get('latest_source') in ('', 'BunkerFuelPrices_Estimate') and src != 'BunkerFuelPrices_Estimate'
        ):
            p['latest_date'] = obs_date
            p['latest_source'] = src
        elif not p.get('latest_source'):
            p['latest_source'] = src

        p.setdefault('_gdate', {})[grade] = obs_date
        p.setdefault('_gsrc', {})[grade] = src
        if grade == 'VLSFO':
            p['vlsfo'] = price
            if src == 'BunkerFuelPrices_Estimate':
                lo_e = sanitize_float(r.get('low_usd'), None)
                hi_e = sanitize_float(r.get('high_usd'), None)
                if lo_e is not None and hi_e is not None:
                    p['_est_range'] = [lo_e, hi_e]
        elif grade in ['MGO', 'LSMGO']: 
            if p['mgo'] is None or grade == 'MGO': p['mgo'] = price
        elif grade in ['IFO380', 'HSFO']: p['ifo380'] = price
        elif grade in ['SS']: p['hi5_spread'] = price
        elif grade in ['BIO']: p['bio'] = price
        elif grade in ['LNG']: p['lng'] = price
        elif grade in ['MEOH']: p['meoh'] = price
        elif grade in ['EUA', 'EUAHFO', 'EUAUSD']: p['eua'] = price

    # Update latest prices from daily_csv (dated 2026-09-07) across ports and composites
    all_targets = {**ports_dict, **composites_dict}
    daily_vlsfo = {}   # entry name -> [(date, price)] from the daily feed
    daily_rows = []    # (entry name, date, grade, price): feeds the monthly series
    for _, r in df_daily.iterrows():
        p_key = r['port']
        p_formatted = p_key.replace('_', ' ').title()
        matched_target = None
        for name, entry in all_targets.items():
            if name.lower() == p_formatted.lower() or name.lower().replace(' ', '') == p_key.replace('_', ''):
                matched_target = entry
                break

        if matched_target:
            grade = str(r['fuel_grade']).upper()
            price = sanitize_float(r['price_usd_mt'])
            d_obs = str(r['date'])
            daily_rows.append((matched_target['name'], d_obs, grade, price))
            if grade == 'VLSFO':
                daily_vlsfo.setdefault(matched_target['name'], []).append((d_obs, price))
            gd = matched_target.setdefault('_gdate', {})
            if d_obs < gd.get(grade, ''):
                continue   # an older daily row never overwrites a newer quote
            gd[grade] = d_obs
            matched_target.setdefault('_gsrc', {})[grade] = 'ShipAndBunker'   # daily feed = Ship & Bunker /prices
            if d_obs > (matched_target['latest_date'] or '') or (
                d_obs == matched_target.get('latest_date') and matched_target.get('latest_source') == 'BunkerFuelPrices_Estimate'
            ):
                matched_target['latest_date'] = d_obs
                matched_target['latest_source'] = 'ShipAndBunker_Daily'
            if grade == 'VLSFO': matched_target['vlsfo'] = price
            elif grade == 'MGO': matched_target['mgo'] = price
            elif grade == 'IFO380': matched_target['ifo380'] = price

    # Ensure Hi-5 spread and spread vs Singapore are calculated
    singapore_vlsfo = ports_dict.get('Singapore', {}).get('vlsfo')
    def _same_week(p):
        # Only difference two grades quoted within a week of each other: Augusta
        # paired a 09-25 VLSFO with a 10-23 HSFO and showed a -$68 Hi-5.
        gd = p.get('_gdate') or {}
        dv, dh = gd.get('VLSFO'), gd.get('IFO380') or gd.get('HSFO')
        if not dv or not dh:
            return True   # dated by the daily feed instead; nothing to compare
        return abs((pd.to_datetime(dv) - pd.to_datetime(dh)).days) <= 7
    def _ss_older(p):
        # A quoted Hi-5 ('SS') is superseded once both grades carry a newer
        # quote: Singapore showed the 10-23 SS of $69 beside 12-07 grades that
        # put the spread at $253.
        gd = p.get('_gdate') or {}
        ss, dv, dh = gd.get('SS'), gd.get('VLSFO'), gd.get('IFO380') or gd.get('HSFO')
        return bool(ss and dv and dh and ss < min(dv, dh))
    for p in list(ports_dict.values()) + list(composites_dict.values()):
        p['is_estimate'] = (p.get('latest_source') == 'BunkerFuelPrices_Estimate')
        est_rng = p.pop('_est_range', None)
        p['estimate_range'] = est_rng if p['is_estimate'] else None
        if p['vlsfo'] and p['ifo380'] and (p['hi5_spread'] is None or p['hi5_spread'] == 0 or _ss_older(p)):
            p['hi5_spread'] = round(p['vlsfo'] - p['ifo380'], 2) if _same_week(p) else None
        # A quoted Hi-5 more than a week older than the VLSFO beside it is not
        # today's spread: Amsterdam paired a 12-08 VLSFO estimate with an
        # October Hi-5 of $76. An estimated VLSFO never makes a Hi-5 either.
        _gd = p.get('_gdate') or {}
        if p['hi5_spread'] is not None and (p['is_estimate'] or (
                _gd.get('SS') and _gd.get('VLSFO') and p['hi5_spread'] != round((p['vlsfo'] or 0) - (p['ifo380'] or 0), 2)
                and (pd.to_datetime(_gd['VLSFO']) - pd.to_datetime(_gd['SS'])).days > 7)):
            p['hi5_spread'] = None
        if p['is_composite']:
            continue
        p['spread_vs_singapore'] = round(p['vlsfo'] - singapore_vlsfo, 2) if (p['vlsfo'] and singapore_vlsfo) else None

    # Prompt 06 §6.1 Outlier Guard: flag prices > 3 sigma from grade cross-port distribution
    for g_key in ['vlsfo', 'mgo', 'ifo380']:
        prices = [p[g_key] for p in ports_dict.values() if p.get(g_key) is not None]
        if len(prices) >= 10:
            arr = np.array(prices)
            mu = float(np.mean(arr))
            sig = float(np.std(arr))
            if sig > 0:
                for p in ports_dict.values():
                    if p.get(g_key) is not None:
                        val = p[g_key]
                        z = (val - mu) / sig
                        if abs(z) >= 3.0:
                            p['is_outlier'] = True
                            p['outlier_flags'].append({
                                'grade': g_key.upper(),
                                'val': val,
                                'zscore': round(z, 2),
                                'mean': round(mu, 1),
                                'std': round(sig, 1)
                            })

    # 1b. Per-port 7-day VLSFO change from the master series (real rows only).
    # For each port: latest VLSFO obs on/before the port's latest_date vs the
    # nearest VLSFO obs on/before (latest - 7 days). 0.0 when history is
    # insufficient. Never fabricated: both endpoints are real master rows.
    try:
        _v = df_master[df_master['grade'] == 'VLSFO'][['port_name', 'observation_date', 'price_usd', 'source']].copy()
        # Estimate rows and observed quotes are separate series: Montevideo's
        # 12-08 estimate against its 10-23 Ship & Bunker quote showed -$357.
        _v['_est'] = _v['source'].astype(str).eq('BunkerFuelPrices_Estimate')
        _v['observation_date'] = pd.to_datetime(_v['observation_date'], errors='coerce')
        _v['price_usd'] = pd.to_numeric(_v['price_usd'], errors='coerce')
        _v = _v.dropna(subset=['observation_date', 'price_usd']).sort_values(['port_name', 'observation_date'])
        for pname, p in {**ports_dict, **composites_dict}.items():
            _pv = _v[_v['port_name'] == pname]
            _g = _pv[_pv['_est'] == bool(p.get('is_estimate'))][['observation_date', 'price_usd']]
            # The daily feed carries the newest quotes for the ports it covers;
            # without it the 8 live ports showed an October change as "7D".
            _dv = None if p.get('is_estimate') else daily_vlsfo.get(p['name'])
            if _dv:
                _g = pd.concat([_g, pd.DataFrame({'observation_date': pd.to_datetime([d for d, _ in _dv]),
                                                   'price_usd': [x for _, x in _dv]})])
                _g = _g.drop_duplicates('observation_date', keep='last').sort_values('observation_date')
            if _g.empty:
                continue
            _latest_dt = pd.to_datetime(p['latest_date'], errors='coerce')
            if pd.isna(_latest_dt):
                _latest_dt = _g['observation_date'].max()
            _cand = _g[_g['observation_date'] <= _latest_dt]
            if _cand.empty:
                continue
            _last = _cand.iloc[-1]
            _ref = _cand[_cand['observation_date'] <= (_last['observation_date'] - pd.Timedelta(days=7))]
            if _ref.empty:
                continue
            p['change_7d'] = round(float(_last['price_usd']) - float(_ref.iloc[-1]['price_usd']), 2)
            p['change_ref_date'] = _ref.iloc[-1]['observation_date'].strftime('%Y-%m-%d')
    except Exception as e:  # graceful: keep 0.0 defaults
        print(f"WARNING: change_7d computation skipped ({e})")

    # 2. Key Macro KPIs — derived live from owned CSVs (no hardcoded levels/deltas).
    # Global composite: latest vs previous obs of global_average_bunker_price in bunker_prices_daily.csv
    kpi_daily = df_daily[df_daily['port'] == 'global_average_bunker_price'].sort_values('date')
    daily_dates = sorted(kpi_daily['date'].unique().tolist())
    def _daily_px(grade, d):
        if d is None:
            return None
        sel = kpi_daily[(kpi_daily['fuel_grade'] == grade) & (kpi_daily['date'] == d)]['price_usd_mt']
        return float(sel.values[0]) if len(sel) else None
    if daily_dates:
        latest_d = daily_dates[-1]
        prev_d = daily_dates[-2] if len(daily_dates) > 1 else daily_dates[-1]
        # No literal fallbacks: a missing grade is None and the card says so.
        def _chg(g):
            a, b = _daily_px(g, latest_d), _daily_px(g, prev_d)
            return round(a - b, 2) if (a is not None and b is not None) else None
        vlsfo_val, mgo_val, ifo_val = _daily_px('VLSFO', latest_d), _daily_px('MGO', latest_d), _daily_px('IFO380', latest_d)
        vlsfo_chg, mgo_chg, ifo_chg = _chg('VLSFO'), _chg('MGO'), _chg('IFO380')
        glob_obs, glob_prev = latest_d, prev_d
    else:
        vlsfo_val = mgo_val = ifo_val = vlsfo_chg = mgo_chg = ifo_chg = glob_obs = glob_prev = None

    sg_hi5 = None
    # Singapore Hi-5 7D delta: prefer daily Singapore spread (VLSFO - IFO380), fallback to master SS
    sg_daily = df_daily[df_daily['port'] == 'singapore'].dropna(subset=['price_usd_mt'])
    sg_hi5_series = []
    if not sg_daily.empty:
        piv = sg_daily.pivot(index='date', columns='fuel_grade', values='price_usd_mt')
        if 'VLSFO' in piv.columns and 'IFO380' in piv.columns:
            valid = piv.dropna(subset=['VLSFO', 'IFO380']).copy()
            valid['spread'] = valid['VLSFO'] - valid['IFO380']
            for d, row in valid.iterrows():
                sg_hi5_series.append({'date': str(d), 'spread': float(row['spread'])})

    if not sg_hi5_series:
        sg_ss = df_master[(df_master['port_name'] == 'Singapore') & (df_master['grade'] == 'SS')].sort_values('observation_date')
        for _, r in sg_ss.iterrows():
            if pd.notna(r['price_usd']) and pd.notna(r['observation_date']):
                sg_hi5_series.append({'date': str(r['observation_date']), 'spread': float(r['price_usd'])})

    if sg_hi5_series:
        sg_hi5_series.sort(key=lambda x: x['date'])
        last_item = sg_hi5_series[-1]
        last_ss_date = last_item['date']
        last_ss = last_item['spread']
        sg_hi5 = round(last_ss, 2)   # value and change now come from one series
        week_ago = (pd.to_datetime(last_ss_date) - pd.DateOffset(days=7)).strftime('%Y-%m-%d')
        priors = [x for x in sg_hi5_series if x['date'] <= week_ago]
        if priors:
            prev_item = priors[-1]
            sg_hi5_chg = round(last_ss - prev_item['spread'], 2)
            hi5_obs, hi5_prev = last_ss_date, prev_item['date']
        elif len(sg_hi5_series) > 1:
            prev_item = sg_hi5_series[-2]
            sg_hi5_chg = round(last_ss - prev_item['spread'], 2)
            hi5_obs, hi5_prev = last_ss_date, prev_item['date']
        else:
            sg_hi5_chg, hi5_obs, hi5_prev = 0.0, last_ss_date, last_ss_date
    else:
        sg_hi5_chg = hi5_obs = hi5_prev = None
    # Scrubber payback period in months for Capesize (CAPEX ~$2.2M, 45 MT/d burn)
    cape_daily_benefit = round(sg_hi5 * 45, 1) if sg_hi5 is not None else None
    payback_months = round(2200000 / (cape_daily_benefit * 28), 1) if cape_daily_benefit and cape_daily_benefit > 0 else None

    # Singapore physical volume: latest MPA monthly + YoY vs same month prior year
    sg_vol_m = df_vol[(df_vol['port'] == 'Singapore') & (df_vol['metric'] == 'Sales_Monthly_MT')].sort_values('period')
    if len(sg_vol_m):
        latest_vol = float(sg_vol_m.iloc[-1]['volume_mt'])
        latest_vol_per = str(sg_vol_m.iloc[-1]['period'])
        yy, mm = latest_vol_per.split('-')
        yoy_match = sg_vol_m[sg_vol_m['period'] == f"{int(yy) - 1}-{mm}"]['volume_mt']
        yoy_pct = round((latest_vol - float(yoy_match.values[0])) / float(yoy_match.values[0]) * 100, 1) if len(yoy_match) else None
    else:
        latest_vol = yoy_pct = latest_vol_per = None

    _eua_px = _eua_date = _eua_pen = None
    try:
        _eua = pd.read_csv(os.path.join(ROOT, 'data', 'derived', 'eu_ets_carbon_daily.csv'))
        _eua = _eua.dropna(subset=['eua_carbon_price_eur_tco2']).sort_values('date')
        if len(_eua):
            _eua_px = sanitize_float(_eua['eua_carbon_price_eur_tco2'].iloc[-1])
            _eua_date = str(_eua['date'].iloc[-1])[:10]
            _pen = pd.to_numeric(_eua.get('capesize_eu_ets_surcharge_usd_day'), errors='coerce').dropna()
            _eua_pen = sanitize_float(_pen.iloc[-1]) if len(_pen) else None
    except Exception as e:
        print(f"WARNING: EUA KPI unavailable ({e})")

    kpis = {
        'global_vlsfo': sanitize_float(vlsfo_val, None),
        'global_vlsfo_chg': vlsfo_chg,
        'global_hsfo': sanitize_float(ifo_val, None),
        'global_hsfo_chg': ifo_chg,
        'global_mgo': sanitize_float(mgo_val, None),
        'global_mgo_chg': mgo_chg,
        'global_obs': glob_obs,
        'global_prev_obs': glob_prev,
        'singapore_hi5': sg_hi5,
        'singapore_hi5_chg': sg_hi5_chg,
        'hi5_obs': hi5_obs,
        'hi5_prev_obs': hi5_prev,
        'scrubber_payback_months': payback_months,
        'cape_scrubber_tce_bonus': cape_daily_benefit,
        # Both used to be literals (72.50 / 1850.0) shown as live KPIs while the
        # chart on the same tab plotted the real series.
        'eu_ets_carbon_eur': _eua_px,
        'eu_ets_obs': _eua_date,
        'eu_ets_daily_penalty_usd': _eua_pen,
        'singapore_monthly_vol_mt': latest_vol,
        'singapore_vol_yoy_pct': yoy_pct,
        'singapore_vol_period': latest_vol_per
    }

    # 3. Monthly Historical Time-Series (2023–2026) for All Global Ports & Regional Benchmarks
    print("Computing monthly historical averages across all ports...")
    df_master['month'] = df_master['observation_date'].str.slice(0, 7)
    # Months after the port archive stopped (2026-10-26) come from the daily
    # feed; without it the default 3-year chart ended in October.
    _msrc = df_master[['port_name', 'observation_date', 'grade', 'price_usd']]
    if daily_rows:
        _msrc = pd.concat([_msrc, pd.DataFrame(daily_rows, columns=['port_name', 'observation_date', 'grade', 'price_usd'])])
        _msrc = _msrc.drop_duplicates(['port_name', 'observation_date', 'grade'], keep='last')
    _msrc = _msrc.assign(month=_msrc['observation_date'].astype(str).str.slice(0, 7))
    g_m = _msrc.groupby(['port_name', 'month', 'grade'])['price_usd'].mean().unstack().reset_index()

    monthly_series = {}
    for pname, p_group in g_m.groupby('port_name'):
        items = []
        for _, r in p_group.sort_values('month').iterrows():
            v_avg = sanitize_float(r.get('VLSFO')) if ('VLSFO' in r and pd.notna(r['VLSFO'])) else None
            m_avg = sanitize_float(r.get('MGO')) if ('MGO' in r and pd.notna(r['MGO'])) else None
            if m_avg is None and 'LSMGO' in r and pd.notna(r['LSMGO']):
                m_avg = sanitize_float(r['LSMGO'])
            h_avg = sanitize_float(r.get('IFO380')) if ('IFO380' in r and pd.notna(r['IFO380'])) else None
            s_avg = sanitize_float(r.get('SS')) if ('SS' in r and pd.notna(r['SS'])) else (round(v_avg - h_avg, 2) if (v_avg and h_avg) else None)
            bio_avg = sanitize_float(r.get('BIO')) if ('BIO' in r and pd.notna(r['BIO'])) else None

            items.append({
                'm': r['month'],
                'vlsfo': v_avg,
                'mgo': m_avg,
                'hsfo': h_avg,
                'hi5': s_avg,
                'bio': bio_avg
            })
        monthly_series[pname] = items

    # 3b. High-Resolution Daily Time-Series (Trailing ~1 Year)
    # Coverage-driven: every port whose master-history trailing window carries
    # >= MIN_DAILY_OBS distinct observation dates earns a daily series (the RPC
    # spot engine publishes business-daily prices for most of the 221-port
    # network; only sparse ports stay monthly-only). The fixed 35-port
    # benchmark allowlist is folded in so previously-daily ports can't regress.
    print("Computing high-resolution daily series (coverage-driven)...")
    MIN_DAILY_OBS = 120  # ~6 months of business days in the 380d window
    BENCHMARK_DAILY_PORTS = [
        'Americas Average', 'APAC Average', 'EMEA Average', 'Global 20 Ports Average',
        'Global 4 Ports Average', 'Global Average Bunker Price', 'Singapore', 'Rotterdam',
        'Fujairah', 'Houston', 'Santos', 'Gibraltar', 'Algeciras', 'Zhoushan',
        'Balboa, Panama', 'LA / Long Beach', 'Antwerp', 'Piraeus', 'Busan', 'Hong Kong',
        'New York', 'Tokyo', 'Las Palmas', 'Durban', 'Colombo', 'Shanghai', 'Ningbo',
        'Qingdao', 'Istanbul', 'Huelva', 'Seattle', 'Vancouver', 'Philadelphia',
        'Valparaiso', 'Khor Al Fakkan'
    ]
    max_date = df_master['observation_date'].max()
    cutoff_date = (pd.to_datetime(max_date) - pd.DateOffset(days=380)).strftime('%Y-%m-%d')
    df_window = df_master[df_master['observation_date'] >= cutoff_date]
    obs_per_port = df_window.groupby('port_name')['observation_date'].nunique()
    coverage_ports = set(obs_per_port[obs_per_port >= MIN_DAILY_OBS].index)
    daily_ports = coverage_ports | set(BENCHMARK_DAILY_PORTS)
    dropped = sorted(set(obs_per_port.index) - daily_ports)
    print(f"Daily-series ports: {len(daily_ports)} "
          f"(coverage >= {MIN_DAILY_OBS} obs: {len(coverage_ports)}, "
          f"benchmark allowlist extras: {len(daily_ports - coverage_ports)}); "
          f"monthly-only: {len(dropped)}")
    df_daily_bench = df_window[df_window['port_name'].isin(daily_ports)]
    g_d = df_daily_bench.groupby(['port_name', 'observation_date', 'grade'])['price_usd'].first().unstack().reset_index()

    daily_series = {}
    for pname, p_group in g_d.groupby('port_name'):
        items = []
        for _, r in p_group.sort_values('observation_date').iterrows():
            v = sanitize_float(r.get('VLSFO')) if ('VLSFO' in r and pd.notna(r['VLSFO'])) else None
            m = sanitize_float(r.get('MGO')) if ('MGO' in r and pd.notna(r['MGO'])) else None
            if m is None and 'LSMGO' in r and pd.notna(r['LSMGO']):
                m = sanitize_float(r['LSMGO'])
            h = sanitize_float(r.get('IFO380')) if ('IFO380' in r and pd.notna(r['IFO380'])) else None
            s = sanitize_float(r.get('SS')) if ('SS' in r and pd.notna(r['SS'])) else (round(v - h, 2) if (v and h) else None)
            bio_val = sanitize_float(r.get('BIO')) if ('BIO' in r and pd.notna(r['BIO'])) else None
            items.append({
                'd': str(r['observation_date']),
                'vlsfo': v,
                'mgo': m,
                'hsfo': h,
                'hi5': s,
                'bio': bio_val
            })
        daily_series[pname] = items

    # Overlay latest daily records from df_daily for dates > max_date
    port_map_daily = {
        'singapore': 'Singapore',
        'rotterdam': 'Rotterdam',
        'antwerp': 'Antwerp',
        'fujairah': 'Fujairah',
        'gibraltar': 'Gibraltar',
        'istanbul': 'Istanbul',
        'piraeus': 'Piraeus',
        'houston': 'Houston',
        'santos': 'Santos',
        'new_york': 'New York',
        'hong_kong': 'Hong Kong',
        'la_/_long_beach': 'LA / Long Beach',
        'americas_average': 'Americas Average',
        'apac_average': 'APAC Average',
        'emea_average': 'EMEA Average',
        'global_20_ports_average': 'Global 20 Ports Average',
        'global_4_ports_average': 'Global 4 Ports Average',
        'global_average_bunker_price': 'Global Average Bunker Price'
    }

    for (p_key, date_val), grp in df_daily[df_daily['date'] > max_date].groupby(['port', 'date']):
        target_port = port_map_daily.get(p_key)
        if target_port and target_port in daily_series:
            v, m, h = None, None, None
            for _, r in grp.iterrows():
                g = str(r['fuel_grade']).upper()
                val = sanitize_float(r['price_usd_mt'])
                if g == 'VLSFO': v = val
                elif g == 'MGO': m = val
                elif g == 'IFO380': h = val
            s = round(v - h, 2) if (v and h) else None
            daily_series[target_port].append({
                'd': str(date_val),
                'vlsfo': v,
                'mgo': m,
                'hsfo': h,
                'hi5': s,
                'bio': None
            })

    # 4. 12-Month Forward Curves: Anchor with M0 spot price & structure metrics (Prompt 06 §6.2)
    fwd_dict = {}
    fwd_meta = {}
    for port in df_fwd['port'].unique():
        fwd_dict[port] = []
        p_fwd = df_fwd[df_fwd['port'] == port].sort_values('month_offset')
        
        # M0 Spot anchor point: the port spot comes from a different feed, so
        # only splice it in when it was observed near the curve's own date.
        # A months-apart anchor produced a fake 'backwardation' kink at M0.
        fwd_asof = str(p_fwd['as_of_date'].dropna().max()) if 'as_of_date' in p_fwd else ''
        spot_port = ports_dict.get(port)
        if spot_port and fwd_asof:
            try:
                if abs((pd.to_datetime(spot_port.get('latest_date')) - pd.to_datetime(fwd_asof)).days) > 10:
                    spot_port = None
            except Exception:
                spot_port = None
        spot_v = spot_port.get('vlsfo') if spot_port else None
        spot_h = spot_port.get('ifo380') if spot_port else None
        spot_m = spot_port.get('mgo') if spot_port else None
        spot_sp = round(spot_v - spot_h, 2) if (spot_v and spot_h) else None
        
        if spot_v is not None:
            fwd_dict[port].append({
                'offset': 0,
                'month': 'Spot',
                'ifo380': spot_h,
                'vlsfo': spot_v,
                'mgo': spot_m,
                'spread': spot_sp
            })
        
        for _, r in p_fwd.iterrows():
            fwd_dict[port].append({
                'offset': int(r['month_offset']),
                'month': str(r['contract_month']),
                'ifo380': sanitize_float(r['ifo380_usd']),
                'vlsfo': sanitize_float(r['vlsfo_usd']),
                'mgo': sanitize_float(r['mgo_usd']),
                'spread': round(sanitize_float(r['vlsfo_usd']) - sanitize_float(r['ifo380_usd']), 2)
            })
            
        pts = [x for x in fwd_dict[port] if x['offset'] > 0 and x['vlsfo'] is not None]
        structure = 'Flat'
        slope_pct = 0.0
        if len(pts) >= 2:
            m1_val = pts[0]['vlsfo']
            m12_val = pts[-1]['vlsfo']
            slope_pct = round(((m12_val - m1_val) / m1_val) * 100, 1)
            structure = 'Contango' if m12_val > m1_val else 'Backwardation'
            
        # as_of is the forward file's own date (it used to borrow the BIX date,
        # labelling a September curve with today's date).
        fwd_meta[port] = {
            'hub': port,
            'provenance': 'BunkerIndex modelled curve — one slope applied per hub',
            'as_of': fwd_asof or None,
            'spot_anchor': bool(spot_port),
            'is_modelled': True,
            'structure': structure,
            'slope_pct': slope_pct
        }

    # 5. Physical Sales Volumes + Singapore Seasonal Envelope (Prompt 06 §6.3)
    volumes_dict = {'Singapore': [], 'Rotterdam': [], 'Singapore_Envelope': []}
    for _, r in df_vol.iterrows():
        p = r['port']
        if p in volumes_dict:
            volumes_dict[p].append({
                'period': str(r['period']),
                'metric': str(r['metric']),
                'volume_mt': sanitize_float(r['volume_mt']),
                'freq': str(r['frequency'])
            })
            
    try:
        sg_rows = [x for x in volumes_dict['Singapore'] if x['metric'] == 'Sales_Monthly_MT']
        month_buckets = {m: [] for m in range(1, 13)}
        for row in sg_rows:
            parts = str(row['period']).split('-')
            if len(parts) == 2:
                yr, mo = int(parts[0]), int(parts[1])
                if 2019 <= yr <= 2025:
                    month_buckets[mo].append(float(row['volume_mt']))
        month_names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
        for mo in range(1, 13):
            vals = month_buckets[mo]
            if vals:
                volumes_dict['Singapore_Envelope'].append({
                    'month': mo,
                    'month_name': month_names[mo - 1],
                    'mean': round(float(np.mean(vals)), 0),
                    'min': round(float(np.min(vals)), 0),
                    'max': round(float(np.max(vals)), 0)
                })
    except Exception as e:
        print(f"WARNING: Singapore envelope calculation skipped ({e})")

    # 6. Scrubber economics from the newest port quotes. This used to copy
    # data/derived/bunker_fuel_spreads.csv, a hand-made six-row table from
    # August (VLSFO $592 at Singapore, EUA a constant 72.50) with no builder.
    # Cape burns ~45 MT/d and a VLCC ~55 MT/d: the daily saving of burning
    # HSFO instead of VLSFO is Hi-5 x burn.
    _newest = max((p['latest_date'] for p in ports_dict.values() if p.get('latest_date')), default=None)
    _fresh_cut = (pd.to_datetime(_newest) - pd.Timedelta(days=7)).strftime('%Y-%m-%d') if _newest else None
    scrubber_table = []
    for p in ports_dict.values():
        gd = p.get('_gdate') or {}
        dv, dh = gd.get('VLSFO'), gd.get('IFO380') or gd.get('HSFO')
        if p.get('hi5_spread') is None or not dv or not dh or not _fresh_cut or min(dv, dh) < _fresh_cut:
            continue
        scrubber_table.append({
            'port': p['name'],
            'region': p['region'],
            'vlsfo': p['vlsfo'],
            'hsfo': p['ifo380'],
            'mgo': p['mgo'],
            'hi5': p['hi5_spread'],
            'cape_tce_premium': round(p['hi5_spread'] * 45),
            'vlcc_tce_premium': round(p['hi5_spread'] * 55),
            'latest_date': min(dv, dh),
        })
    scrubber_table.sort(key=lambda x: x['hi5'], reverse=True)
    # Same table to data/derived/bunker_fuel_spreads.csv, which the question
    # router grounds answers on; it used to be the hand-made August file.
    if scrubber_table:
        try:
            pd.DataFrame([{
                'port': r['port'], 'region': r['region'],
                'vlsfo_price_usd_mt': r['vlsfo'], 'hsfo_price_usd_mt': r['hsfo'], 'mgo_price_usd_mt': r['mgo'],
                'hi5_spread_usd_mt': r['hi5'],
                'cape_scrubber_tce_premium_usd_d': r['cape_tce_premium'],
                'vlcc_scrubber_tce_premium_usd_d': r['vlcc_tce_premium'],
                'eu_ets_co2_price_eur_mt': _eua_px,
                'capesize_eu_ets_cost_usd_d': _eua_pen,
                'quote_date': r['latest_date'],
                'source': 'Ship & Bunker prices page; EUA from data/derived/eu_ets_carbon_daily.csv',
            } for r in scrubber_table]).to_csv(SPREAD_CSV, index=False, lineterminator='\n')
        except Exception as e:
            print(f"WARNING: bunker_fuel_spreads.csv not written ({e})")

    # 7. BIX Macro Benchmarks
    bix_list = []
    for _, r in df_bix.iterrows():
        bix_list.append({
            'date': str(r['observation_date']),
            'index': str(r['index_code']),
            'grade': str(r['grade']),
            'price': sanitize_float(r['price_usd']),
            'change': sanitize_float(r['change_usd']),
            'change_pct': sanitize_float(r['change_pct']),
            'low': sanitize_float(r['low_usd']),
            'high': sanitize_float(r['high_usd'])
        })

    import datetime as _dt
    _gen_at = _dt.datetime.now(_dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    _latest_obs = str(max(str(df_master['observation_date'].max()), str(df_daily['date'].max())))
    # Promoted Scrubber Spread (Hi-5) ranking table (Prompt 06 §6.3)
    # Hi-5 ranking: quotes within 90 days of the newest only. A 2021 Hi-5
    # ranked beside this week's says nothing about scrubber economics today.
    _rank_cut = (pd.to_datetime(_newest) - pd.Timedelta(days=90)).strftime('%Y-%m-%d') if _newest else ''
    scrubber_ranking = []
    for p in ports_dict.values():
        if p.get('hi5_spread') is not None and (p.get('latest_date') or '') >= _rank_cut:
            scrubber_ranking.append({
                'port': p['name'],
                'region': p['region'],
                'country': p['country'],
                'vlsfo': p['vlsfo'],
                'hsfo': p['ifo380'],
                'hi5': p['hi5_spread'],
                'spread_vs_singapore': p['spread_vs_singapore'],
                'latest_date': p['latest_date']
            })
    scrubber_ranking.sort(key=lambda x: x['hi5'], reverse=True)

    summary = {
        'meta': {
            'generated_at': _gen_at,
            'latest_observation_date': _latest_obs,
            'records_processed': len(df_master) + len(df_daily) + len(df_bix) + len(df_fwd) + len(df_vol),
            'unique_ports_count': len(ports_dict),
            'true_physical_ports_count': len(ports_dict),
            'composites_count': len(composites_dict),
            'grades': ['VLSFO', 'MGO', 'LSMGO', 'IFO380', 'SS_Hi5', 'BIO', 'LNG', 'MEOH', 'EUA_Carbon'],
            'sources': ['Ship & Bunker RPC Archive + PORT_CHART (18 series daily)',
                        'CPC Corporation Taiwan Open Data XML (dataset 25578)',
                        'BunkerFuelPrices (53 non-S&B ports spot + daily digests + 13w weekly history + 38 distance-weighted VLSFO estimates)',
                        'Bulugo JSON (50 non-S&B ports)', 'OilMonster regional tables',
                        'MABUX free daily sample',
                        'Bunker Index BIX Suites', 'MPA Singapore', 'Port of Rotterdam Authority', 'USDA AMS'],
            'daily_feed_ports': sorted(k for k in daily_vlsfo if k in ports_dict),
        },
        'kpis': kpis,
        # grade_dates: the date of each grade's quote. A port's latest_date is its
        # newest grade; its LNG or methanol quote can be weeks older.
        # grade_sources: who published each grade's quote (Ship & Bunker, Bulugo, BFP, ...).
        'ports': [dict({k: v for k, v in p.items() if k not in ('_gdate', '_gsrc')},
                       grade_dates=p.get('_gdate') or {}, grade_sources=p.get('_gsrc') or {}) for p in ports_dict.values()],
        'composites': [{k: v for k, v in p.items() if k not in ('_gdate', '_gsrc')} for p in composites_dict.values()],
        'macro_benchmarks': [{k: v for k, v in p.items() if k not in ('_gdate', '_gsrc')} for p in macro_dict.values()],
        'scrubber_ranking': scrubber_ranking,
        'monthly_series': monthly_series,
        'daily_series': daily_series,
        'forward_curves_12m': fwd_dict,
        'forward_curves_meta': fwd_meta,
        'physical_volumes': volumes_dict,
        'scrubber_economics': scrubber_table,
        'benchmarks_bix': bix_list,
        'bix_history': bix_history_payload
    }

    # Write output
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, 'w', encoding='utf-8', newline="\n") as f:
        json.dump(summary, f, separators=(',', ':'))

    size_kb = os.path.getsize(OUT_JSON) / 1024
    print(f"Successfully generated {OUT_JSON}: {len(ports_dict)} ports, size={size_kb:.1f} KB")

if __name__ == '__main__':
    build_bunker_summary()
