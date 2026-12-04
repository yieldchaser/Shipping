"""Scorecard export: directional forecast hit-rate by publisher x segment.

Data: claims with kind='forecast' and a direction (up/down/flat), joined to the
publisher via document. A claim is "matched" when the claim text names one of the
curated benchmark segments (see BENCHMARKS below) AND the benchmark series has
realised observations over the forecast horizon.

Horizon parsing rules (documented in the meta block):
  - horizon field when non-empty and parseable; else parsed from the claim text.
  - "next week"/"this week"/"next week"/"this week"        -> 7 days
  - "coming weeks"/"next couple of weeks"                  -> 21 days
  - "this month"/"next month"/"coming month"/"short term"  -> 30 days
  - "near term"/"short-term"                               -> 60 days
  - "this quarter"/"next quarter"/"Q1..Q4"/"quarter"       -> 90 days
  - "coming months"/"next months"                          -> 120 days
  - "second half"/"H2"                                     -> 180 days
  - "this year"/"next year"/"year end"/"year-end"          -> 365 days
  - a bare 4-digit year Y -> 31 Dec(Y) - published date
  - "by 20XX"/"in 20XX" (future-dated)                     -> horizon to that year end
  - anything else -> unresolvable (claim marked open, not scored)

Direction semantics: a forecast direction up/down is matched to the realised
change of the benchmark series between the claim's published date and
published + horizon. A "flat" claim counts a hit when |change| < 0.5% of the
start value; up/down count a hit when the sign matches. When the horizon has
not yet elapsed (claim date + horizon > kb_through) the claim is open, not
scored, and never counted as a miss.

Benchmark segments (segment -> series-name pattern; the first series in the
category whose name matches and has >= 2 observations is used):
    vlcc        TD3C TCE rate_current
    suezmax     Suezmax 1YR TC rate_usd_day_current
    aframax     Aframax TCE Average rate_current
    mr_lr       MR1/MR Pacific Basket rate_current
    capesize    BCI TC Average rate_current
    panamax     Panamax 1YR TC rate_usd_day_current
    supramax    Supramax 1YR TC rate_usd_day_current
    handysize   Handy 1YR TC rate_usd_day_current
    brent       Crude Oil ICE Brent price_current
    coal        Steam Coal Richards Bay price_current
    lng         (reserved: no series in DB, left null)
    lpg         (reserved: no series in DB, left null)
    container   (reserved: no series in DB, left null)
    iron_ore    (reserved: no series in DB, left null)

When no benchmark series exists for a segment the claims for that segment are
still listed under `open` (unresolved), never scored.

Output: data/kb_site/scorecard.json
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import duckdb
import math

from kb.site_export import OUT, connect, kb_through, meta_block, validate_against, write_json

# segment -> (label, series-name sql pattern, series metric keyword)
BENCHMARKS = {
    "vlcc":      ("TD3C TCE",         "name ilike '%td3c%' and name ilike '%tce%' and name ilike '%rate_current%'"),
    "suezmax":   ("Suezmax 1YR TC",   "name ilike '%suezmax%' and name ilike '%1yr%' and name ilike '%rate_usd_day_current%'"),
    "aframax":   ("Aframax TCE Avg",  "name ilike '%aframax%' and name ilike '%tce%' and name ilike '%rate_current%'"),
    "mr_lr":     ("MR Pacific Basket","name ilike '%mr%' and name ilike '%basket%' and name ilike '%rate_current%'"),
    "capesize":  ("BCI TC Average",   "name ilike '%bci%' and name ilike '%tc average%' and name ilike '%rate_current%'"),
    "panamax":   ("Panamax 1YR TC",   "name ilike '%panamax%' and name ilike '%1yr%' and name ilike '%rate_usd_day_current%'"),
    "supramax":  ("Supramax 1YR TC",  "name ilike '%supramax%' and name ilike '%1yr%' and name ilike '%rate_usd_day_current%'"),
    "handysize": ("Handy 1YR TC",     "name ilike '%handy%' and name ilike '%1yr%' and name ilike '%rate_usd_day_current%'"),
    "brent":     ("ICE Brent",        "name ilike '%brent%' and name ilike '%price_current%'"),
    "coal":      ("Steam Coal RB",    "name ilike '%steam coal%' and name ilike '%price_current%'"),
    "lng":       ("LNG rate",         None),
    "lpg":       ("LPG rate",         None),
    "container": ("Container index",  None),
    "iron_ore":  ("Iron ore index",   None),
}

SEGMENT_KEYS = {  # segment -> claim-text keyword (plural-safe)
    "vlcc": ("vlcc",),
    "suezmax": ("suezmax",),
    "aframax": ("aframax",),
    "mr_lr": ("mr1", "mr2", "mr ", "lr1", "lr2", "medium range", "product tanker"),
    "capesize": ("capesize", "cape size", "bci"),
    "panamax": ("panamax", "kamsarmax"),
    "supramax": ("supramax", "ultramax", "handymax", "bsi"),
    "handysize": ("handysize", "handy"),
    "brent": ("brent",),
    "coal": ("coal",),
    "lng": ("lng", "liquefied natural gas"),
    "lpg": ("lpg", "liquefied petroleum gas"),
    "container": ("container", "boxship", "teu", "feu", "scfi"),
    "iron_ore": ("iron ore", "iron-ore", "c5", "c3", "tubarao"),
}

HORIZON_RULES = [
    (re.compile(r"next week|this week|over the week", re.I), 7),
    (re.compile(r"coming weeks|next couple of weeks|couple of weeks", re.I), 21),
    (re.compile(r"this month|next month|coming month|within a month|short term(?!\b)", re.I), 30),
    (re.compile(r"near term|short-term", re.I), 60),
    (re.compile(r"next quarter|this quarter|over the quarter|\bQ[1-4]\b|\bq[1-4]\b", re.I), 90),
    (re.compile(r"coming months|next months|in the months", re.I), 120),
    (re.compile(r"second half|h2|first half|h1", re.I), 180),
    (re.compile(r"this year|next year|year[ -]?end|by year[ -]?end", re.I), 365),
]
FUTURE_YEAR = re.compile(r"(?:by|in|to|for)\s+(20\d\d)")


def _horizon_days(text: str, horizon_field: str) -> int | None:
    """Parse a forecast horizon in days from the horizon field or the claim text."""
    src = f"{horizon_field or ''} {text}"
    for rx, days in HORIZON_RULES:
        if rx.search(src):
            return days
    m = FUTURE_YEAR.search(src)
    if m:
        return None  # future-dated year: horizon = to that year end (computed later)
    return None


def _segment_of_claim(text: str) -> list[str]:
    out = []
    t = f" {text.lower()} "
    for seg, keys in SEGMENT_KEYS.items():
        if any(k in t for k in keys):
            out.append(seg)
    return out


def _pick_benchmark(con, seg: str) -> tuple[str, str] | None:
    """(series_id, name) for the benchmark series of `seg`, or None."""
    pat = BENCHMARKS.get(seg)
    if not pat or not pat[1]:
        return None
    rows = con.execute(f"""
        select s.series_id, s.name, count(*) n
        from series s join observation o on o.series_id = s.series_id
        where {pat[1]} group by 1, 2 having count(*) >= 2 order by n desc limit 1
    """).fetchall()
    if not rows:
        return None
    return rows[0][0], rows[0][1]


def _series_at(con, series_id: str, on: str) -> float | None:
    """The observation value on/just-before `on`, else None."""
    r = con.execute("""
        select o.value from observation o
        where o.series_id = ? and o.period_from <= ? and o.value is not null
        order by o.period_from desc limit 1
    """, [series_id, on]).fetchone()
    return r[0] if r else None


def _realised_direction(con, series_id: str, start: str, end: str) -> str | None:
    """'up'/'down'/'flat' over [start, end], or None when not enough data."""
    a = _series_at(con, series_id, start)
    b = _series_at(con, series_id, end)
    if a is None or b is None or a == 0:
        return None
    chg = (b - a) / abs(a)
    if abs(chg) < 0.005:
        return "flat"
    return "up" if chg > 0 else "down"


def _wilson(p: float, n: int) -> tuple[float, float]:
    if n == 0:
        return (None, None)
    z = 1.96
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, (c - half) / d), min(1.0, (c + half) / d))


def build_scorecard() -> Path:
    con = connect()
    try:
        through = kb_through(con)
        # all forecast claims with direction + publisher
        claims = con.execute("""
            select c.claim_id, c.text_printed, c.horizon, c.direction, c.published_at,
                   d.publisher_id
            from claim c join document d on d.doc_id = c.doc_id
            where c.kind = 'forecast' and c.direction in ('up', 'down', 'flat')
              and c.published_at is not null and d.publisher_id is not null
              and d.public_ok
            order by c.published_at
        """).fetchall()

        bench: dict[str, tuple[str, str]] = {}
        for seg in BENCHMARKS:
            b = _pick_benchmark(con, seg)
            if b:
                bench[seg] = b

        rows = []
        open_calls = []
        for cid, text, hfield, direction, published, publisher in claims:
            if not text:
                continue
            segs = _segment_of_claim(text)
            if not segs:
                continue  # no named segment -> not scorable
            seg = segs[0]  # first (priority) segment only
            b = bench.get(seg)
            bid = b[0] if b else None
            bname = b[1] if b else None
            days = _horizon_days(text, hfield)
            pub = published.isoformat()

            # future-dated year horizon: end = year end of that year
            if days is None and hfield:
                m = FUTURE_YEAR.search(f"{hfield} {text}")
                if m:
                    target = f"{m.group(1)}-12-31"
                    end = target
                else:
                    end = None
            elif days is not None:
                end = (published + __import__("datetime").timedelta(days=days)).isoformat()
            else:
                end = None

            if not bid:
                open_calls.append({"claim_id": cid, "publisher": publisher, "segment": seg,
                                   "direction": direction, "quote": text[:400],
                                   "published": pub, "reason": "no benchmark series for segment"})
                continue
            if not end or not through or end > through:
                open_calls.append({"claim_id": cid, "publisher": publisher, "segment": seg,
                                   "direction": direction, "quote": text[:400],
                                   "published": pub, "reason": "horizon not yet elapsed"})
                continue
            actual = _realised_direction(con, bid, pub, end)
            if actual is None:
                open_calls.append({"claim_id": cid, "publisher": publisher, "segment": seg,
                                   "direction": direction, "quote": text[:400],
                                   "published": pub, "reason": "no realised series values in window"})
                continue
            hit = 1 if (direction == actual) else (1 if direction == "flat" and actual == "flat" else 0)
            rows.append({
                "claim_id": cid, "publisher": publisher, "segment": seg,
                "direction": direction, "actual": actual, "hit": bool(hit),
                "published": pub, "horizon_days": days, "benchmark": bname,
                "quote": text[:400],
            })

        # per publisher x segment aggregate
        by = {}
        for r in rows:
            by.setdefault((r["publisher"], r["segment"]), []).append(r)
        agg = []
        for (publisher, seg), rs in by.items():
            n = len(rs)
            h = sum(1 for r in rs if r["hit"])
            p = h / n
            lo, hi = _wilson(p, n)
            agg.append({"publisher": publisher, "segment": seg, "n": n, "hits": h,
                        "hit_rate": round(p, 4), "wilson_95_ci": [round(lo, 4), round(hi, 4)]})

        # recent resolved + open (with quotes)
        recent_resolved = sorted(rows, key=lambda r: r["published"], reverse=True)[:20]
        recent_open = sorted(open_calls, key=lambda r: r["published"], reverse=True)[:20]

        ranked = [a for a in agg if a["n"] >= 20]
        ranked.sort(key=lambda a: (-a["n"], a["publisher"]))

        meta = meta_block(con, source_counts={
            "forecast_claims": len(claims),
            "matched": len(rows),
            "open": len(open_calls),
            "benchmark_segments": len(bench),
        })
        meta["horizon_rules"] = [str(r.pattern) for r, _ in HORIZON_RULES]
        meta["benchmark_series"] = {seg: (BENCHMARKS[seg][0], b[1] if b else None)
                                    for seg, b in bench.items()}

        out = {
            "meta": meta,
            "by_publisher_segment": agg,
            "ranked_publishers": ranked,
            "recent_resolved": recent_resolved,
            "open_calls": recent_open,
            "benchmarks": {seg: (BENCHMARKS[seg][0], b[1] if b else None)
                           for seg, b in bench.items()},
        }
        path = OUT / "scorecard.json"
        write_json(path, out)
        print(f"scorecard: {len(rows)} matched, {len(open_calls)} open, "
              f"{len(agg)} publisher-segment cells, {len(ranked)} ranked (n>=20)")
        return path
    finally:
        con.close()


def validate_scorecard() -> list[str]:
    path = OUT / "scorecard.json"
    if not path.exists():
        return ["scorecard.json missing"]
    obj = json.loads(path.read_text(encoding="utf-8"))
    return validate_against({
        "meta": {},
        "by_publisher_segment": {"type": "array", "required": True},
        "ranked_publishers": {"type": "array"},
        "recent_resolved": {"type": "array"},
        "open_calls": {"type": "array"},
        "benchmarks": {"type": "dict"},
    }, obj)


if __name__ == "__main__":
    build_scorecard()
