#!/usr/bin/env python3
"""
fetch_live_etf_quotes.py
========================
Fetches latest market quotes for freight ETFs (BDRY, BWET) and writes
an authoritative JSON cache to `data/etf/live_quotes.json`.

This provides:
1. Instant, zero-CORS baseline live pricing for the browser terminal.
2. 15-to-30 minute fresh snapshot fallback when client-side CORS proxies are unavailable.
3. Multi-source fallback (Yahoo Finance -> CNBC -> Stooq).
"""

import sys
import os
import json
import time
import argparse
import urllib.request
import urllib.parse
from datetime import datetime, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_PATH = os.path.join(REPO_ROOT, "data", "etf", "live_quotes.json")
TICKERS = ["BDRY", "BWET"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}


def fetch_yahoo_quote(ticker: str) -> dict:
    """Fetch quote from Yahoo Finance API."""
    urls = [
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1m&range=1d",
        f"https://query2.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1m&range=1d",
    ]
    for url in urls:
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=8) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    res = payload.get("chart", {}).get("result", [{}])[0]
                    meta = res.get("meta", {})
                    price = meta.get("regularMarketPrice")
                    prev_close = meta.get("chartPreviousClose") or meta.get("previousClose")
                    if price is not None and not isinstance(price, (int, float)):
                        price = float(price)
                    if prev_close is not None and not isinstance(prev_close, (int, float)):
                        prev_close = float(prev_close)

                    if price is not None and price > 0:
                        chg = (price - prev_close) if prev_close else 0.0
                        chg_pct = (chg / prev_close * 100) if prev_close and prev_close > 0 else 0.0
                        market_time = meta.get("regularMarketTime")
                        mkt_iso = datetime.fromtimestamp(market_time, tz=timezone.utc).isoformat() if market_time else None
                        
                        return {
                            "symbol": ticker,
                            "price": round(price, 4),
                            "previous_close": round(prev_close, 4) if prev_close else None,
                            "change": round(chg, 4),
                            "change_percent": round(chg_pct, 4),
                            "regular_market_day_high": meta.get("regularMarketDayHigh"),
                            "regular_market_day_low": meta.get("regularMarketDayLow"),
                            "regular_market_volume": meta.get("regularMarketVolume"),
                            "market_time_utc": mkt_iso,
                            "currency": meta.get("currency", "USD"),
                            "exchange": meta.get("exchangeName", "NYSEArca"),
                            "source": "yahoo_finance",
                        }
        except Exception as e:
            continue
    return None


def fetch_cnbc_quote(ticker: str) -> dict:
    """Fallback: fetch quote from CNBC webservice."""
    url = (
        f"https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?"
        f"symbols={ticker}&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json"
    )
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status == 200:
                payload = json.loads(resp.read().decode("utf-8"))
                fq = payload.get("FormattedQuoteResult", {}).get("FormattedQuote", [{}])[0]
                last = fq.get("last")
                if last:
                    price = float(str(last).replace(",", ""))
                    prev_close_str = fq.get("previous_day_closing")
                    prev_close = float(str(prev_close_str).replace(",", "")) if prev_close_str else None
                    chg_pct_str = fq.get("change_pct")
                    chg_pct = float(str(chg_pct_str).replace("%", "").replace(",", "")) if chg_pct_str else 0.0
                    chg_str = fq.get("change")
                    chg = float(str(chg_str).replace(",", "")) if chg_str else 0.0

                    return {
                        "symbol": ticker,
                        "price": round(price, 4),
                        "previous_close": round(prev_close, 4) if prev_close else None,
                        "change": round(chg, 4),
                        "change_percent": round(chg_pct, 4),
                        "regular_market_day_high": float(fq.get("high", 0)) if fq.get("high") else None,
                        "regular_market_day_low": float(fq.get("low", 0)) if fq.get("low") else None,
                        "regular_market_volume": int(fq.get("volume", 0)) if fq.get("volume") else None,
                        "market_time_utc": fq.get("last_time"),
                        "currency": "USD",
                        "exchange": "NYSEArca",
                        "source": "cnbc",
                    }
    except Exception:
        pass
    return None


# --- Extended / overnight sessions (US 23/5 trading from 2026-12-06) -------
# Since Sunday 2026-12-06 NYSE Arca (BDRY/BWET's listing venue) and Nasdaq run
# an overnight session 21:00-04:00 ET on top of pre-market (04:00-09:30) and
# after-hours (16:00-20:00). Freight ETFs barely trade there: the first BDRY
# overnight print was 16 shares at -15% vs Friday's close with no bid or ask.
# Those prints are NOT a price. The headline price, change, NAV premium, 52w
# range and daily history stay on the regular 09:30-16:00 ET session; this
# block is stored separately and tagged so the site can show it as context.
EXT_MIN_VOLUME = 1000        # shares traded in the session
EXT_MAX_SPREAD_PCT = 1.0     # (ask - bid) / mid
EXT_MAX_NAV_GAP_PCT = 3.0    # |price / NAV - 1|


def _num(x):
    try:
        return float(str(x).replace("$", "").replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None


def _et_to_utc_iso(stamp: str):
    """'Dec 6, 2026 9:40 PM ET' -> ISO UTC string (None if unparseable)."""
    try:
        from zoneinfo import ZoneInfo
        dt = datetime.strptime(stamp.replace(" ET", "").strip(), "%b %d, %Y %I:%M %p")
        return dt.replace(tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc).isoformat()
    except Exception:
        return None


def fetch_nasdaq_extended(ticker: str, regular_price, nav, regular_time_utc=None, regular_volume=None):
    """Last extended-session trade from Nasdaq's quote API, with a quality tag.

    Returns None during the regular session or when no extended trade exists.
    """
    url = f"https://api.nasdaq.com/api/quote/{ticker}/info?assetclass=etf"
    try:
        # api.nasdaq.com answers 403 to urllib's request shape; requests passes.
        import requests
        r = requests.get(url, headers={**HEADERS, "Accept": "application/json"}, timeout=10)
        r.raise_for_status()
        data = (r.json() or {}).get("data") or {}
    except Exception as e:
        print(f"  [EXT] {ticker}: Nasdaq extended-session quote unavailable ({type(e).__name__})")
        return None
    status = str(data.get("marketStatus") or "")
    pd_ = data.get("primaryData") or {}
    stamp = str(pd_.get("lastTradeTimestamp") or "")
    if not stamp or stamp.lower().startswith("closed") or status.lower() in ("open", "market open"):
        return None
    price = _num(pd_.get("lastSalePrice"))
    if not price or price <= 0:
        return None
    trade_utc = _et_to_utc_iso(stamp)
    # A print older than the regular session we already hold is not news.
    if trade_utc and regular_time_utc and trade_utc <= regular_time_utc:
        return None
    # Classify by the trade's own ET clock time: the exchange status label
    # names the session running *now*, which can differ from the last trade's.
    session = "extended"
    try:
        hm = datetime.strptime(stamp.replace(" ET", "").strip(), "%b %d, %Y %I:%M %p")
        mins = hm.hour * 60 + hm.minute
        session = ("after_hours" if 16 * 60 <= mins < 20 * 60 else
                   "pre_market" if 4 * 60 <= mins < 9 * 60 + 30 else
                   "overnight" if (mins >= 21 * 60 or mins < 4 * 60) else "extended")
    except ValueError:
        pass
    vol = _num(pd_.get("volume"))
    # Nasdaq's after-hours volume is the day's cumulative total (regular +
    # after-hours); take the regular session out to get the session's own size.
    if session == "after_hours" and vol is not None and regular_volume and vol >= regular_volume:
        vol = vol - regular_volume
    bid, ask = _num(pd_.get("bidPrice")), _num(pd_.get("askPrice"))
    spread = ((ask - bid) / ((ask + bid) / 2) * 100) if (bid and ask and ask >= bid) else None
    vs_close = ((price / regular_price - 1) * 100) if regular_price else None
    vs_nav = ((price / nav - 1) * 100) if nav else None
    reasons = []
    if vol is None or vol < EXT_MIN_VOLUME:
        reasons.append(f"{int(vol or 0):,} shares traded")
    if spread is None:
        reasons.append("no two-sided quote")
    elif spread > EXT_MAX_SPREAD_PCT:
        reasons.append(f"bid/ask spread {spread:.1f}%")
    if vs_nav is not None and abs(vs_nav) > EXT_MAX_NAV_GAP_PCT:
        reasons.append(f"{vs_nav:+.1f}% vs NAV")
    return {
        "session": session,
        "session_label": status,
        "price": round(price, 4),
        "trade_time_et": stamp,
        "trade_time_utc": trade_utc,
        "volume": int(vol) if vol is not None else None,
        "bid": bid, "ask": ask,
        "spread_pct": round(spread, 2) if spread is not None else None,
        "vs_regular_close_pct": round(vs_close, 2) if vs_close is not None else None,
        "vs_nav_pct": round(vs_nav, 2) if vs_nav is not None else None,
        "quality": "thin" if reasons else "indicative",
        "quality_reasons": reasons,
        "source": "nasdaq",
    }


def fetch_quote_with_fallback(ticker: str) -> dict:
    """Attempt primary Yahoo fetch, then fallback to CNBC."""
    q = fetch_yahoo_quote(ticker)
    if q:
        return q
    q = fetch_cnbc_quote(ticker)
    if q:
        return q
    return None


def run_pipeline(dry_run: bool = False) -> dict:
    """Execute live quote retrieval and write bundle."""
    now_iso = datetime.now(timezone.utc).isoformat()
    bundle = {
        "schema_version": "1.0",
        "updated_at_utc": now_iso,
        "quotes": {}
    }

    print(f"[{now_iso}] Fetching ETF quotes for {TICKERS}...")
    success_count = 0

    amplify_metrics_file = os.path.join(REPO_ROOT, "data", "etf", "amplify_daily_metrics.json")
    amp_metrics = {}
    if os.path.exists(amplify_metrics_file):
        try:
            with open(amplify_metrics_file, "r", encoding="utf-8") as f:
                amp_metrics = json.load(f)
        except Exception:
            pass

    for ticker in TICKERS:
        q = fetch_quote_with_fallback(ticker)
        if q:
            if ticker in amp_metrics:
                q["navPrice"] = amp_metrics[ticker].get("nav")
                q["netAssets"] = amp_metrics[ticker].get("net_assets")
                q["sharesOutstanding"] = amp_metrics[ticker].get("shares_outstanding")
            ext = fetch_nasdaq_extended(ticker, q.get("price"), q.get("navPrice"),
                                        q.get("market_time_utc"), q.get("regular_market_volume"))
            if ext:
                q["extended"] = ext
                print(f"  [EXT] {ticker}: {ext['session']} ${ext['price']:.2f} "
                      f"({ext['volume']} sh) quality={ext['quality']} {ext['quality_reasons']}")
            bundle["quotes"][ticker] = q
            success_count += 1
            print(f"  [OK] {ticker}: ${q['price']:.2f} ({q['change_percent']:+.2f}%) via {q['source']}")
        else:
            print(f"  [WARN] Failed to fetch live quote for {ticker}")

    unchanged = False
    if os.path.exists(OUTPUT_PATH):
        try:
            with open(OUTPUT_PATH, "r", encoding="utf-8") as f:
                unchanged = json.load(f).get("quotes") == bundle["quotes"]
        except Exception:
            unchanged = False

    if not dry_run and success_count > 0 and unchanged:
        # Off-hours polls mostly see the same quotes; do not churn a commit
        # just to move updated_at_utc.
        print("[OK] Quotes unchanged; file left as is.")
    elif not dry_run and success_count > 0:
        os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
        with open(OUTPUT_PATH, "w", encoding="utf-8", newline="\n") as f:
            json.dump(bundle, f, indent=2)
        print(f"[OK] Wrote {OUTPUT_PATH} ({success_count}/{len(TICKERS)} quotes)")
    elif dry_run:
        print("[DRY-RUN] Output not written to disk.")

    return bundle


def main():
    parser = argparse.ArgumentParser(description="Fetch live quotes for BDRY and BWET ETFs.")
    parser.add_argument("--dry-run", action="store_true", help="Execute without writing to disk.")
    args = parser.parse_args()

    bundle = run_pipeline(dry_run=args.dry_run)
    if len(bundle["quotes"]) == 0:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
