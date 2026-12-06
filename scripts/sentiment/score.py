"""Stage 2: LLM scoring of sentiment units (W1).

Reads data/sentiment/units.parquet.gz, labels each unit with DeepSeek-V4-Flash
(AMD Token Lab, OpenAI-compatible):

  tone_now   : -2..+2, the desk's tone on the market NOW (vs last week).
  outlook    : -2..+2, the forward call; null if the unit makes none.
  horizon    : days / weeks / months / null (timeframe of `outlook`).
  confidence : 0..1, how confident the desk sounds.
  drivers[]  : short list of named drivers (tonnage, cargo, weather, geo...).
  quote      : verbatim substring of the unit used as evidence (anti-fabrication).

Each unit is scored in batches (BATCH units per call). Quotes must be a
substring of the unit text (normalised). Cache by text_hash in
data/sentiment/scores.jsonl.gz so runs resume after a crash.

Run:  python -m scripts.sentiment.score [--limit N] [--source S] [--force]
Writes: data/sentiment/scores.parquet.gz and data/sentiment/scores.jsonl.gz
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

from scripts.sentiment.common import (
    OUT, SCORE_KEYS, call_with_retry, clean_text, json_dump, text_hash,
)

BATCH = 8
MAX_TOKENS = 1200
MODEL = "DeepSeek-V4-Flash"  # case-sensitive on tokenlab

SYSTEM = (
    "You label short freight-market commentary written by shipbrokers. "
    "For every unit in the batch, output JSON with keys: "
    "i, tone_now (-2..+2), outlook (-2..+2 or null), "
    "horizon (days|weeks|months|null), confidence (0..1), drivers (array of "
    "2-4 short nouns), quote (a verbatim substring of the unit text that backs "
    "the tone_now call). "
    "tone_now is the tone of the CURRENT market level vs the previous week "
    "(positive = firmer/bullish/rising). outlook is the forward call the desk "
    "makes for the near term (null if the text gives no forward view). "
    "horizon must be null when outlook is null. "
    "quote MUST be a verbatim substring of the unit text (same words, same "
    "order), ideally 8-20 words; copy it exactly, do not paraphrase. "
    "Return only one JSON object: {\"results\": [...]}."
)

USER_TEMPLATE = (
    "Label each unit below with the schema in the system prompt. "
    "Segment for context: {segment} (issue date {issue_date}).\n\n"
    "{units}\n\n"
    "Respond ONLY with the JSON object."
)


def _make_messages(units: list[dict]) -> list[dict]:
    body = "\n\n".join(f"[{i}] {u['text']}" for i, u in enumerate(units))
    user = USER_TEMPLATE.format(segment=units[0]["segment"],
                                issue_date=units[0]["issue_date"], units=body)
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": user}]


def _parse_results(text: str) -> list[dict]:
    """Extract the JSON results array from a model reply (tolerant of
    markdown fences / prose)."""
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return []
    try:
        obj = json.loads(m.group(0))
    except Exception:
        return []
    if isinstance(obj, dict):
        res = obj.get("results") or []
    elif isinstance(obj, list):
        res = obj
    else:
        return []
    return res if isinstance(res, list) else []


def _int_bounded(v, lo, hi, allow_none=False):
    if v is None or v == "":
        return None if allow_none else 0
    try:
        x = int(round(float(v)))
    except (TypeError, ValueError):
        return None if allow_none else 0
    return max(lo, min(hi, x))


def _norm_horizon(v):
    if v is None:
        return None
    s = str(v).strip().lower()
    for cand in ("days", "weeks", "months"):
        if cand in s:
            return cand
    return None


def _conf(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(max(0.0, min(1.0, x)), 2)


def _drivers(v):
    if not v:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()][:6]
    return [str(v).strip()]


def _quote_valid(quote: str, text: str) -> bool:
    """Quote must be a verbatim substring of the unit (normalised)."""
    q = re.sub(r"\s+", " ", str(quote)).strip().lower()
    t = re.sub(r"\s+", " ", text).strip().lower()
    if not q or len(q) < 6:
        return False
    return q in t


def _score_batch(units: list[dict], model: str, keys: list[str]) -> list[dict]:
    """One LLM call for a batch; returns per-unit labels or [] on failure."""
    out = call_with_retry(model, _make_messages(units), max_tokens=MAX_TOKENS,
                          temperature=0.0, keys=keys)
    if not out["ok"]:
        return []
    text = (out["data"].get("choices") or [{}])[0].get("message", {}).get("content", "")
    results = _parse_results(text)
    if not results:
        return []
    by_idx = {}
    for r in results:
        try:
            by_idx[int(r.get("i"))] = r
        except (TypeError, ValueError):
            continue
    labeled = []
    for idx, u in enumerate(units):
        r = by_idx.get(idx, {})
        quote = str(r.get("quote", ""))
        if not _quote_valid(quote, u["text"]):
            quote = ""
        labeled.append({
            "text_hash": u["text_hash"],
            "source": u["source"],
            "issue_date": u["issue_date"],
            "segment": u["segment"],
            "source_ref": u["source_ref"],
            "text": u["text"],
            "tone_now": _int_bounded(r.get("tone_now"), -2, 2),
            "outlook": _int_bounded(r.get("outlook"), -2, 2, allow_none=True),
            "horizon": _norm_horizon(r.get("horizon")),
            "confidence": _conf(r.get("confidence")),
            "drivers": _drivers(r.get("drivers")),
            "quote": quote,
        })
    return labeled


def _load_cache(path: Path) -> dict:
    if not path.exists():
        return {}
    cache = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
                cache[rec["text_hash"]] = rec
            except Exception:
                continue
    return cache


def _append_cache(path: Path, recs: list[dict]):
    with gzip.open(path, "at", encoding="utf-8") as fh:
        for rec in recs:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def score_units(units: pd.DataFrame, model: str = MODEL, force: bool = False,
                cache: Path | None = None, keys: list[str] | None = None,
                workers: int = 6) -> pd.DataFrame:
    """Score all units, resuming from cache, thread-parallel. Returns df."""
    if cache is None:
        cache = OUT / "scores.jsonl.gz"
    if keys is None:
        keys = SCORE_KEYS
    cache_map = {} if force else _load_cache(cache)

    import threading
    lock = threading.Lock()
    n_new = 0
    n_cached = 0
    n_fail = 0

    # collect uncached batches first
    batches = []
    batch = []
    for _, r in units.iterrows():
        h = r["text_hash"]
        if h in cache_map:
            n_cached += 1
            continue
        d = r.to_dict()
        d["text_hash"] = h
        batch.append(d)
        if len(batch) == BATCH:
            batches.append(batch)
            batch = []
    if batch:
        batches.append(batch)

    def work(b):
        res = _score_batch(b, model, keys)
        if res:
            with lock:
                _append_cache(cache, res)
                n_new_ = len(res)
            return res, 0
        return [], len(b)

    all_rows = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(work, b) for b in batches]
        for f in as_completed(futs):
            res, nfail = f.result()
            with lock:
                all_rows.extend(res)
                n_new += len(res)
                n_fail += nfail

    # merge cached (input order) + newly scored, deduped by text_hash
    seen = set()
    rows = []
    for _, r in units.iterrows():
        h = r["text_hash"]
        if h in cache_map and h not in seen:
            rows.append(cache_map[h])
            seen.add(h)
    for rec in all_rows:
        if rec["text_hash"] not in seen:
            rows.append(rec)
            seen.add(rec["text_hash"])

    out = pd.DataFrame(rows)
    if len(out) == 0:
        out = pd.DataFrame(columns=["text_hash", "source", "issue_date", "segment",
                                    "source_ref", "text", "tone_now", "outlook",
                                    "horizon", "confidence", "drivers", "quote"])
    out["outlook"] = out["outlook"].where(pd.notna(out["outlook"]), None)
    out["horizon"] = out["horizon"].where(pd.notna(out["horizon"]), None)
    print(f"scores: {len(out)} (new {n_new}, cached {n_cached}, failed {n_fail})")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--source", default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()

    units_path = OUT / "units.parquet.gz"
    df = pd.read_parquet(units_path)
    if args.source:
        df = df[df["source"] == args.source]
    if args.limit:
        df = df.head(args.limit)

    scored = score_units(df, model=args.model, force=args.force, keys=SCORE_KEYS)

    if args.no_write:
        return 0

    # merge back onto full unit set: rows already scored + placeholder for rest
    full = pd.read_parquet(units_path)
    if args.source or args.limit:
        merged = full.merge(scored.drop(columns=["source", "issue_date", "segment",
                                                 "source_ref", "text"]),
                            on="text_hash", how="left")
    else:
        merged = scored

    out_pq = OUT / "scores.parquet.gz"
    merged.to_parquet(out_pq, compression="gzip", index=False)
    print(f"wrote {out_pq} rows={len(merged)}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
