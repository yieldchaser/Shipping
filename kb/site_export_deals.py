"""Deals export: S&P sales, newbuildings and demolitions from the KB transaction views.

Data: v_sale, v_newbuilding, v_demolition (one row per transaction + mention_count;
a transaction is deduped by mention_count — a deal mentioned in several issues
counts once, and rows with mention_count = 0 are dropped as unconfirmed).

Two windows:
  - latest 12 weeks (from the newest transaction date, weekly buckets)
  - monthly history, 5 years (month buckets)

Per segment: count, median price, and price-per-age trend where computable.
Segments come from the vessel entity attrs (sector/class); rows whose vessel has
no attrs are bucketed under "unclassified". The price-per-age trend is a simple
linear fit of price_usd_m vs (deal year - built year) over sales with both; it is
computed only when >= 3 points, else null with a reason.

Output: data/kb_site/deals.json
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.site_export import OUT, connect, kb_through, meta_block, validate_against, write_json

MONTHS = 60  # 5-year monthly history


def _segment_of(entity_attrs: dict | None) -> str:
    if not entity_attrs:
        return "unclassified"
    cls = entity_attrs.get("class")
    sec = entity_attrs.get("sector")
    if cls:
        return str(cls).strip() or "unclassified"
    if sec:
        return str(sec).strip()
    return "unclassified"


def _median(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    n = len(s)
    if n % 2:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2


def _price_age_trend(points: list[tuple[int, float]]) -> dict | None:
    """Linear fit price vs age (age = deal_year - built). Returns slope/slope_per_year."""
    pts = [(max(0, age), price) for age, price in points]
    if len(pts) < 3:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx == 0:
        return None
    slope = sxy / sxx
    intercept = my - slope * mx
    r = (sxy / (sxx ** 0.5 * sum((y - my) ** 2 for y in ys) ** 0.5)
         if sum((y - my) ** 2 for y in ys) else None)
    return {"n": n, "slope_usd_m_per_year": round(slope, 3),
            "intercept_usd_m": round(intercept, 2),
            "r": round(r, 4) if r is not None else None}


def _load(con, view: str) -> list[dict]:
    rows = con.execute(f"""
        select v.date_from, v.price, v.mention_count, v.vessel_name,
               e.attrs
        from {view} v
        left join entity e on e.entity_id = v.vessel_id
        where v.mention_count > 0 and v.date_from is not null
    """).fetchall()
    out = []
    for d, price, mc, vname, attrs in rows:
        p = None
        if price is not None and price != "null":
            try:
                p = float(price)
            except (TypeError, ValueError):
                p = None
        built = None
        parsed = None
        if attrs:
            if isinstance(attrs, str):
                try:
                    parsed = json.loads(attrs)
                except (TypeError, ValueError):
                    parsed = None
            elif isinstance(attrs, dict):
                parsed = attrs
        if parsed:
            built = parsed.get("built")
        out.append({"date": d.isoformat(), "price": p, "mention_count": mc,
                    "vessel": vname, "segment": _segment_of(parsed),
                    "built": built})
    return out


def _window_start(latest: dt.date, months: int) -> str:
    """YYYY-MM of the oldest month in a `months`-month window ending at latest's month."""
    idx = latest.year * 12 + latest.month - 1 - (months - 1)
    return f"{idx // 12}-{idx % 12 + 1:02d}"


def _bucket(items: list[dict], key: str, window: dt.date, months: int) -> dict[str, list]:
    """Bucket items into [window, window-months) keyed by YYYY-MM."""
    out: dict[str, list] = {}
    cursor = dt.date(window.year, window.month, 1)
    for _ in range(months):
        k = f"{cursor.year}-{cursor.month:02d}"
        out[k] = []
        cursor = dt.date(cursor.year - (1 if cursor.month == 1 else 0),
                         (cursor.month - 2) % 12 + 1, 1) if cursor.month == 1 \
            else dt.date(cursor.year, cursor.month - 1, 1)
    for it in items:
        d = dt.date.fromisoformat(it["date"])
        k = f"{d.year}-{d.month:02d}"
        if k in out:
            out[k].append(it)
    return {k: v for k, v in out.items() if v}


def _summarize(items: list[dict]) -> dict:
    prices = [it["price"] for it in items if it["price"] is not None]
    trend_pts = [(it["date"][:4], it["price"]) for it in items
                 if it["price"] is not None and it["built"] is not None]
    age_pts = [(int(it["date"][:4]) - int(it["built"]), it["price"])
               for it in items if it["price"] is not None and it["built"] is not None]
    return {
        "count": len(items),
        "median_price_usd_m": _median(prices),
        "with_price": len(prices),
        "price_per_age": _price_age_trend(age_pts) if len(age_pts) >= 3 else
                         ({"n": len(age_pts), "reason": "fewer than 3 priced sales with built year"}
                          if age_pts else None),
    }


def build_deals() -> Path:
    con = connect()
    try:
        through = kb_through(con) or dt.date.today().isoformat()
        latest = dt.date.fromisoformat(through)
        # clamp to the newest transaction date
        r = con.execute("select max(date_from) from transaction where kind in ('sale','newbuild_order','demolition')").fetchone()
        if r and r[0]:
            latest = r[0]

        kinds = {
            "sales": "v_sale",
            "newbuildings": "v_newbuilding",
            "demolitions": "v_demolition",
        }
        data = {k: _load(con, v) for k, v in kinds.items()}

        # latest 12 weeks: bucket by ISO week (Mon-start)
        week_start = {}
        for kind, items in data.items():
            by_week: dict[str, list] = {}
            for it in items:
                d = dt.date.fromisoformat(it["date"])
                iso = d.isocalendar()
                wk = f"{iso[0]}-W{iso[1]:02d}"
                by_week.setdefault(wk, []).append(it)
            week_start[kind] = []
            for wk in sorted(by_week, reverse=True)[:12]:
                y, w = int(wk.split("-W")[0]), int(wk.split("-W")[1])
                monday = dt.date.fromisocalendar(y, w, 1)
                week_start[kind].append({
                    "week": wk,
                    "date": monday.isoformat(),
                    "total": _summarize(by_week[wk]),
                    "segments": {seg: _summarize(its) for seg, its in
                                 _group_segments(by_week[wk]).items()},
                })

        # monthly 5-year
        monthly = {}
        for kind, items in data.items():
            buckets = _bucket(items, None, latest, MONTHS)
            monthly[kind] = [
                {"month": k,
                 "total": _summarize(v),
                 "segments": {seg: _summarize(its) for seg, its in _group_segments(v).items()}}
                for k, v in sorted(buckets.items())
            ]

        meta = meta_block(con, source_counts={
            "sales": len(data["sales"]), "newbuildings": len(data["newbuildings"]),
            "demolitions": len(data["demolitions"]),
            "latest_transaction_date": latest.isoformat(),
            "months": MONTHS,
        })
        window_from = _window_start(latest, MONTHS)
        meta["windows"] = {
            "source_counts": "all-time deduped transaction rows (every date, oldest to latest_transaction_date)",
            "monthly_5y": {
                "from": window_from, "to": latest.strftime("%Y-%m"),
                "counts": {k: sum(m["total"]["count"] for m in monthly[k]) for k in monthly},
                "note": f"last {MONTHS} calendar months only; rows dated before {window_from} are in "
                        "source_counts but not in the monthly series",
            },
            "latest_12_weeks": {
                "counts": {k: sum(w["total"]["count"] for w in week_start[k]) for k in week_start},
                "note": "newest 12 ISO weeks that contain at least one transaction",
            },
            "rows_before_monthly_window": {
                k: sum(1 for it in data[k] if it["date"][:7] < window_from) for k in data},
        }
        meta["dedup"] = ("transaction rows deduped by mention_count; mention_count = 0 "
                         "(unconfirmed) rows are dropped")
        meta["price_per_age"] = ("linear fit price_usd_m vs (deal year - built year); "
                                 "null when fewer than 3 points")

        out = {"meta": meta,
               "latest_12_weeks": week_start,
               "monthly_5y": monthly,
               }
        path = OUT / "deals.json"
        write_json(path, out)
        print(f"deals: {sum(len(v) for v in data.values())} txn rows, "
              f"{len(week_start['sales'])} week buckets, {len(monthly['sales'])} month buckets")
        return path
    finally:
        con.close()


def _group_segments(items: list[dict]) -> dict[str, list]:
    out: dict[str, list] = {}
    for it in items:
        out.setdefault(it["segment"], []).append(it)
    return out


def validate_deals() -> list[str]:
    path = OUT / "deals.json"
    if not path.exists():
        return ["deals.json missing"]
    obj = json.loads(path.read_text(encoding="utf-8"))
    return validate_against({"meta": {}, "latest_12_weeks": {"type": "dict", "required": True},
                             "monthly_5y": {"type": "dict", "required": True}}, obj)


if __name__ == "__main__":
    build_deals()
