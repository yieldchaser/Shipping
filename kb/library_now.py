"""Broker Library "now" digest: data/kb_site/library/now.json.

What a visitor sees as "this week in the market", one page:
  - flags: notable items (from summaries' flag field) in the newest 14-day
    window that actually has data.
  - segments: prevailing tone per vessel segment (up/down/flat) over that
    window, with the brokers/dates/verbatim quotes backing each call.
  - changes: what flipped vs the previous 14-day window.

Anchor: the KB's newest document (meta.kb_through). Wall-clock "last 14d" is
usually empty (KB is frozen) so the digest reports the newest data window and
says so explicitly. This is a pure-data build: no LLM calls, deterministic,
resumable, safe to re-run whenever more summaries are cached.

Usage:
    python -X utf8 kb/library_now.py
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.library_index import LIB_DIR
from kb.library_summarize import CACHE, VALID_DIRS
from kb.site_export import write_json

NOW_PATH = LIB_DIR / "now.json"
WINDOW_DAYS = 14

# canonical segment order (same as the index)
SEGMENT_ORDER = ["Capesize", "Panamax", "Supramax", "Handysize", "VLCC", "Suezmax",
                 "Aframax", "LR2", "LR1", "MR", "LNG", "LPG", "Container", "Crude",
                 "Clean", "Other"]


def _load_summaries() -> dict[str, dict]:
    """doc_id -> summary dict, from the per-doc cache files."""
    out: dict[str, dict] = {}
    for p in CACHE.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        s = d.get("summary")
        if isinstance(s, dict) and s.get("summary"):
            out[d["doc_id"]] = s
    return out


def _load_issues() -> tuple[list[dict], dict]:
    """All issues from every publisher shard (index.json/now.json excluded)."""
    issues: list[dict] = []
    for p in sorted(LIB_DIR.glob("*.json")):
        if p.name in ("index.json", "now.json"):
            continue
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for it in obj.get("issues", []):
            issues.append(it)
    return issues


def _window_bounds(kb_through: str) -> tuple[dt.date, dt.date, dt.date, dt.date]:
    """(cur_start, cur_end, prev_start, prev_end) as dates."""
    end = dt.date.fromisoformat(kb_through[:10])
    cur_start = end - dt.timedelta(days=WINDOW_DAYS - 1)
    prev_end = cur_start - dt.timedelta(days=1)
    prev_start = prev_end - dt.timedelta(days=WINDOW_DAYS - 1)
    return cur_start, end, prev_start, prev_end


def _tone(calls: list[dict]) -> dict | None:
    """Prevailing direction among calls; None if no calls."""
    if not calls:
        return None
    c = Counter(x["direction"] for x in calls)
    top = c.most_common(1)[0][0]
    return {"direction": top, "up": c.get("up", 0), "down": c.get("down", 0),
            "flat": c.get("flat", 0), "total": len(calls)}


def build_now() -> Path:
    issues = _load_issues()
    sums = _load_summaries()

    # join: issue -> summary where cached
    for it in issues:
        s = sums.get(it["doc_id"])
        if s:
            it["summary"] = s
    summarized = sum(1 for it in issues if it.get("summary"))

    # anchor on the KB's newest doc
    dates = [it["published_at"] for it in issues if it.get("published_at")]
    kb_through = max(dates) if dates else dt.date.today().isoformat()
    cur_start, cur_end, prev_start, prev_end = _window_bounds(kb_through)

    today = dt.date.today().isoformat()
    wall_14_start = (dt.date.today() - dt.timedelta(days=WINDOW_DAYS - 1)).isoformat()

    def in_cur(it: dict) -> bool:
        d = it.get("published_at") or ""
        return bool(d) and cur_start.isoformat() <= d <= cur_end.isoformat()

    def in_prev(it: dict) -> bool:
        d = it.get("published_at") or ""
        return bool(d) and prev_start.isoformat() <= d <= prev_end.isoformat()

    cur_issues = [it for it in issues if in_cur(it)]
    prev_issues = [it for it in issues if in_prev(it)]
    cur_summarized = [it for it in cur_issues if it.get("summary")]

    # --- flags: newest window, most recent first
    flags = []
    for it in cur_summarized:
        f = (it.get("summary") or {}).get("flag")
        if f:
            flags.append({
                "doc_id": it["doc_id"], "publisher": it["publisher_id"],
                "series": it.get("series"), "date": it.get("published_at"),
                "flag": f,
                "summary": (it.get("summary") or {}).get("summary"),
            })
    flags.sort(key=lambda x: x["date"] or "0000", reverse=True)

    # --- per-segment tone, current window (brokers cited)
    segments: dict[str, dict] = {}
    for it in cur_summarized:
        for call in (it.get("summary") or {}).get("market_calls") or []:
            seg = call.get("segment")
            if seg not in SEGMENT_ORDER:
                continue
            d = call.get("direction")
            if d not in VALID_DIRS:
                continue
            slot = segments.setdefault(seg, {"calls": []})
            slot["calls"].append({
                "direction": d, "quote": call.get("quote"),
                "publisher": it["publisher_id"], "series": it.get("series"),
                "date": it.get("published_at"), "doc_id": it["doc_id"],
            })
    for seg, slot in segments.items():
        tone = _tone(slot["calls"])
        brokers: dict[str, Counter] = {}
        for c in slot["calls"]:
            b = f'{c["publisher"]} · {c.get("series") or ""}'.strip(" ·")
            brokers.setdefault(b, Counter())[c["direction"]] += 1
        # only include a segment if it has enough signal (>=2 calls) OR any call
        segments[seg] = {
            "tone": tone,
            "n_calls": len(slot["calls"]),
            "brokers": [
                {"name": b, "direction": cb.most_common(1)[0][0], "n": sum(cb.values())}
                for b, cb in sorted(brokers.items(),
                                    key=lambda kv: -sum(kv[1].values()))
            ],
        }

    # --- changes vs prior window
    def seg_tone_of(issue_list: list[dict]) -> dict[str, str]:
        t: dict[str, Counter] = defaultdict(Counter)
        for it in issue_list:
            for call in (it.get("summary") or {}).get("market_calls") or []:
                seg = call.get("segment")
                d = call.get("direction")
                if seg in SEGMENT_ORDER and d in VALID_DIRS:
                    t[seg][d] += 1
        return {seg: c.most_common(1)[0][0] for seg, c in t.items() if c}

    cur_tone = seg_tone_of(cur_summarized)
    prev_summarized = [it for it in prev_issues if it.get("summary")]
    prev_tone = seg_tone_of(prev_summarized)
    shifts = []
    for seg in sorted(set(cur_tone) | set(prev_tone)):
        c, p = cur_tone.get(seg), prev_tone.get(seg)
        if c and p and c != p:
            shifts.append({"segment": seg, "from": p, "to": c})

    prev_flags = [(it.get("summary") or {}).get("flag")
                  for it in prev_summarized if (it.get("summary") or {}).get("flag")]

    coverage = {
        "kb_through": kb_through,
        "window_start": cur_start.isoformat(),
        "window_end": cur_end.isoformat(),
        "docs_in_window": len(cur_issues),
        "summarized_in_window": len(cur_summarized),
        "docs_prev_window": len(prev_issues),
        "summarized_prev_window": len(prev_summarized),
    }

    now_obj = {
        "meta": _meta(kb_through, summarized, len(issues)),
        "now": today,
        "kb_through": kb_through,
        "last_14d_by_wallclock": {
            "window_start": wall_14_start,
            "window_end": today,
            "docs": sum(1 for it in issues
                        if it.get("published_at") and wall_14_start <= it["published_at"] <= today),
            "note": ("KB has no documents in the last 14 wall-clock days "
                     "(latest is " + kb_through + "); digest uses the newest data window.")
                     if kb_through < wall_14_start else "wall-clock window has data",
        },
        "coverage": coverage,
        "flags": flags[:60],
        "segments": segments,
        "changes": {
            "direction_shifts": shifts,
            "n_flags_prev_window": len(prev_flags),
            "n_flags_cur_window": len(flags),
        },
        "counts": {
            "issues": len(issues),
            "summarized": summarized,
            "summarized_pct": round(100.0 * summarized / len(issues), 1) if issues else 0,
        },
    }
    write_json(NOW_PATH, now_obj)
    print(f"now.json: kb_through={kb_through} window={cur_start}..{cur_end} "
          f"docs={coverage['docs_in_window']} summarized={coverage['summarized_in_window']} "
          f"flags={len(flags)} segments={len(segments)} shifts={len(shifts)}")
    return NOW_PATH


def _meta(kb_through: str, summarized: int, issues: int) -> dict:
    # meta_block needs a live duckdb connection; this build is DB-free so write
    # an equivalent block with the source counts from this build.
    import time
    return {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "kb_through": kb_through,
        "source_counts": {"issues": issues, "summaries": summarized},
        "schema_version": "1.0.0",
    }


if __name__ == "__main__":
    build_now()
