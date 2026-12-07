"""Sentiment v2: date-blind dual-score labelling on a -5..+5 scale.

Every broker statement ("unit", see units.py) gets two independent scores,
both from the shipowner's point of view (+5 = extreme tightness / owners have
pricing power, -5 = distress / earnings at or below OPEX):

  spot     : tone of the trading week the text describes (null if the text
             says nothing about current freight / market conditions).
  outlook  : the desk's forward view for the next 4-12 weeks (null if none).
  hedge    : 0..1, share of hedged / conditional language ("uncertain",
             "could", "depends on", "remains to be seen").
  drivers  : 1-4 short driver nouns.
  quote    : verbatim evidence substring (validated; dropped if not found).

Controls (see docs/INTEL_REDESIGN.md):
  * date-blind: four-digit years, ISO dates and "January 9"-style dates are
    masked before the text reaches the model, so it cannot lean on memory of
    known crises;
  * anchored few-shot rubric, temperature 0;
  * results cached in data/sentiment/scores_v2.jsonl.gz keyed by
    (text_hash, PROMPT_VERSION) -> resumable and cheap on weekly runs;
  * calibration: `--golden` scores data/sentiment/golden_v2.json and reports
    MAE vs the reference labels (gate MAE <= 0.5).

Providers (first one with a key wins, in order):
  AMD Token Lab (local ~/.dsh credentials), GROQ_API_KEY, OPENROUTER_API_KEY.

Run:
  python -m scripts.sentiment.score_v2 --golden
  python -m scripts.sentiment.score_v2 [--since 2019-01-01] [--sources ...] [--limit N] [--workers 6]
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

from scripts.sentiment.common import OUT, key_pool

PROMPT_VERSION = "v2.1"
BATCH = 6
CACHE = OUT / "scores_v2.jsonl.gz"
SCORES = OUT / "scores_v2.parquet.gz"
GOLDEN = OUT / "golden_v2.json"

# --------------------------------------------------------------------------
# Date masking
# --------------------------------------------------------------------------
_MONTHS = ("jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
           "aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?")
_RE_ISO = re.compile(r"\b(19|20)\d{2}[-/.]\d{1,2}[-/.]\d{1,2}\b")
_RE_DMY = re.compile(r"\b\d{1,2}[-/.]\d{1,2}[-/.](19|20)?\d{2}\b")
_RE_MDY = re.compile(rf"\b({_MONTHS})\.?\s+\d{{1,2}}(st|nd|rd|th)?,?\s+(19|20)\d{{2}}\b", re.I)
_RE_DMY_TXT = re.compile(rf"\b\d{{1,2}}(st|nd|rd|th)?\s+({_MONTHS})\.?,?\s+(19|20)\d{{2}}\b", re.I)
_RE_YEAR = re.compile(r"(?<![\d$.,])(19[5-9]\d|20[0-4]\d)(?![\d,.]?\d)")
_RE_WEEK = re.compile(r"\bweek\s*\d{1,2}\s*/\s*(19|20)?\d{2}\b", re.I)


def mask_dates(text: str) -> str:
    t = _RE_ISO.sub("[DATE]", text)
    t = _RE_MDY.sub("[DATE]", t)
    t = _RE_DMY_TXT.sub("[DATE]", t)
    t = _RE_DMY.sub("[DATE]", t)
    t = _RE_WEEK.sub("week [N]", t)
    t = _RE_YEAR.sub("[YEAR]", t)
    # Strip link noise / tags that carry no tone
    t = re.sub(r"\[([^\]]*)\]\((https?://|\.\./)[^)]*\)", r"\1", t)
    t = re.sub(r"\*\*Tags:\*\*.*$", "", t, flags=re.S)
    t = re.sub(r"For daily (dry bulk|tanker) (market )?assessments.*?(\.|$)", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


# --------------------------------------------------------------------------
# Prompt
# --------------------------------------------------------------------------
RUBRIC = """Scale, shipowner's view (same scale for spot and outlook):
+5 acute peak / extreme tightness: multi-year or all-time highs, no prompt tonnage, charterers scrambling, owners dictate terms
+4 strong expansion: sharply rising rates, depleted tonnage lists, strong enquiry in the main load areas
+3 broadly bullish: firm week across the main routes, solid cargo volumes, clear upward momentum
+2 constructive / firming: steady gains, healthy enquiry, owners gaining some leverage
+1 mildly positive: slight upward bias, resilient tone
 0 neutral / balanced: sideways, mixed regions that cancel out, holiday-quiet, balanced list
-1 mildly soft: modest drift lower, muted enquiry, struggling to hold gains
-2 soft / under pressure: lengthening tonnage list, sliding rates, charterers gaining leverage
-3 broadly bearish: broad declines across key routes, oversupply, weak near-term demand
-4 severe weakness: steep discounts, prolonged tonnage overhang, minimal enquiry
-5 extreme trough / distress: multi-year lows, earnings at or below OPEX, lay-ups or scrapping talk"""

ANCHORS = [
    ("VLCC", "The sound of silence has been deafening in the VLCC market in the week gone by. Lack of MEG enquiry, a correspondingly long position list, galloping bunker prices, and charterers seeming well covered by own tonnage or COA arrangements. The Atlantic has offered a couple of opportunities, but every successive fixture has seen lower numbers concluded. All in all, a lacklustre picture, with daily returns yet again well below OPEX - and few if any signs of improvement in the short term.",
     -5, -3),
    ("Aframax", "The North Sea/Baltic market hit its lowest level since early month of February when we had cheaper bunker prices. Despite a few injection stems a long tonnage list coupled with less fuel enquiries put charterers in a position to test rates. No surrounding markets provide owners with any better alternatives, so we expect rates to move sideways for now. Rates have come off this week and we expect this to continue in the week to come, at best moving sideways.",
     -2, -2),
    ("VLCC", "The WAF VLCC market remained quiet throughout the week, with limited visible activity. Early fixtures suggested slight downward pressure from the Atlantic, though rates later stabilised as the tonnage list stayed relatively balanced. The week closed with steady sentiment, as low volumes and limited fresh cargoes kept freight largely unchanged.",
     0, None),
    ("Capesize", "The Capesizes finally found a floor and the West Australia route was concluded excess mid 12 levels, expected to improve further later this week. C3 is still not being very active, but now signs of stronger fixtures done excess index levels. Period activity remains slow, illustrating the firm sentiment and great expectations for next year.",
     1, 2),
    ("Handysize", "Handysize carriers also enjoyed a firmer tone across most regions. The Continent and Mediterranean strengthened gradually, while South America and the US Gulf retained momentum. Asian demand remained healthy, helped by limited vessel supply.",
     2, None),
    ("Tankers", "Another week for the history books in the crude and clean markets with the latter now also on fire with spot rates hitting all-time high levels.",
     5, None),
]

SYSTEM = (
    "You score short shipbroker market commentary. Dates and years are masked on purpose; "
    "judge only the words. For each unit return: i, spot, outlook, hedge, drivers, quote.\n"
    "spot = integer -5..+5 for the market conditions of the week described (null only if the text "
    "says nothing about current freight or market conditions, e.g. pure fleet statistics or company news).\n"
    "outlook = integer -5..+5 for the forward view the desk states for the coming weeks "
    "(null if no forward view is stated; do not infer one from spot).\n"
    "spot and outlook are independent: a strong week with a cautious outlook is e.g. spot +4, outlook -1.\n"
    "Score the segment named in the header; if the text covers several regions, weigh them by how much "
    "the text says about each. Use the full scale; reserve +/-5 for the extreme anchors.\n"
    "hedge = 0..1 share of hedged or conditional language. drivers = 1-4 short nouns "
    "(e.g. tonnage list, iron ore, weather, sanctions). quote = 8-25 words copied verbatim "
    "from the unit that best supports spot.\n\n" + RUBRIC + "\n\n"
    "Reply with one json object: {\"results\": [{\"i\":0,\"spot\":..,\"outlook\":..,\"hedge\":..,"
    "\"drivers\":[..],\"quote\":\"..\"}, ...]}"
)


def _anchor_block() -> str:
    lines = ["Calibration examples (already scored):"]
    for seg, txt, sp, ou in ANCHORS:
        lines.append(f"- [{seg}] \"{txt}\" -> spot {sp:+d}, outlook {'null' if ou is None else f'{ou:+d}'}")
    return "\n".join(lines)


ANCHOR_TEXT = _anchor_block()


def make_messages(units: list[dict]) -> list[dict]:
    body = "\n\n".join(f"[{i}] segment={u['segment']}\n{mask_dates(u['text'])[:2400]}"
                       for i, u in enumerate(units))
    user = (ANCHOR_TEXT + "\n\nScore these units. Return json only.\n\n" + body)
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


# --------------------------------------------------------------------------
# Providers
# --------------------------------------------------------------------------
class Provider:
    def __init__(self, name, url, model, keys, rpm):
        self.name, self.url, self.model, self.keys = name, url, model, keys
        self.min_gap = 60.0 / max(1, rpm)
        self._lock = threading.Lock()
        self._last = [0.0] * len(keys)
        self._i = 0
        self.cost = 0.0

    def _next_key(self):
        with self._lock:
            i = self._i % len(self.keys)
            self._i += 1
            wait = self._last[i] + self.min_gap - time.time()
            self._last[i] = max(time.time(), self._last[i] + self.min_gap)
        if wait > 0:
            time.sleep(wait)
        return self.keys[i]

    def chat(self, messages, max_tokens=1600):
        last = None
        for attempt in range(6):
            key = self._next_key()
            body = {"model": self.model, "messages": messages, "max_tokens": max_tokens,
                    "temperature": 0.0, "response_format": {"type": "json_object"}}
            req = urllib.request.Request(self.url, data=json.dumps(body).encode(),
                                         headers={"Authorization": f"Bearer {key}",
                                                  "Content-Type": "application/json",
                                                  "User-Agent": "shipping-sentiment/2"})
            try:
                with urllib.request.urlopen(req, timeout=180) as r:
                    d = json.loads(r.read().decode())
                c = (d.get("usage") or {}).get("cost")
                if c:
                    with self._lock:
                        self.cost += float(c)
                return d["choices"][0]["message"]["content"] or ""
            except urllib.error.HTTPError as e:
                last = f"http_{e.code}"
                if e.code in (401, 403):
                    raise RuntimeError(f"{self.name}: auth failed ({e.code})")
                time.sleep(min(60, 3 * 2 ** attempt))
            except Exception as e:  # network
                last = type(e).__name__
                time.sleep(min(60, 3 * 2 ** attempt))
        raise RuntimeError(f"{self.name}: retries exhausted ({last})")


def get_provider(prefer: str | None = None) -> Provider:
    cands = []
    amd = key_pool(["AMD_TOKENLAB_API_KEY_1", "AMD_TOKENLAB_API_KEY_11"])  # _2 (and its copies _4.._10) has no points left this period
    if amd:
        cands.append(Provider("amd", "https://api.tokenlab.amd.com/v1/chat/completions",
                              os.environ.get("SENT_V2_MODEL", "DeepSeek-V4.1-Flash"), amd, 18))
    if os.environ.get("GROQ_API_KEY"):
        cands.append(Provider("groq", "https://api.groq.com/openai/v1/chat/completions",
                              os.environ.get("SENT_V2_GROQ_MODEL", "openai/gpt-oss-120b"),
                              [os.environ["GROQ_API_KEY"]], 25))
    if os.environ.get("OPENROUTER_API_KEY"):
        cands.append(Provider("openrouter", "https://openrouter.ai/api/v1/chat/completions",
                              os.environ.get("SENT_V2_OR_MODEL", "deepseek/deepseek-chat-v3.1"),
                              [os.environ["OPENROUTER_API_KEY"]], 30))
    if os.environ.get("GEMINI_API_KEY"):
        cands.append(Provider("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                              os.environ.get("SENT_V2_GEMINI_MODEL", "gemini-3.5-flash-lite"),
                              [os.environ["GEMINI_API_KEY"]], 15))
    if prefer:
        cands = [c for c in cands if c.name == prefer] or cands
    if not cands:
        raise RuntimeError("no LLM provider configured for sentiment v2")
    return cands[0]


def get_providers(first: str | None = None) -> list[Provider]:
    """Every configured provider, `first` (by name) moved to the front, for callers that fail over.

    Includes GitHub Models, which needs no key we supply: inside GitHub Actions the workflow's own
    GITHUB_TOKEN works when the job grants `permissions: models: read` (free tier, rate-limited).
    """
    cands = []
    tok = os.environ.get("GITHUB_MODELS_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if tok:
        cands.append(Provider("github", "https://models.github.ai/inference/chat/completions",
                              os.environ.get("ASK_GH_MODEL", "openai/gpt-4.1"), [tok], 10))
    for name in ("amd", "groq", "openrouter", "gemini"):
        try:
            cands.append(get_provider(prefer=name))
        except RuntimeError:
            break
    seen, out = set(), []
    for c in cands:
        if c.name not in seen:
            seen.add(c.name)
            out.append(c)
    if first:
        out.sort(key=lambda c: c.name != first)
    if not out:
        raise RuntimeError("no LLM provider configured (set GITHUB_TOKEN with models: read, or an API key)")
    return out


# --------------------------------------------------------------------------
# Parsing / validation
# --------------------------------------------------------------------------
def _score(v):
    if v is None or (isinstance(v, str) and v.strip().lower() in ("", "null", "none", "n/a")):
        return None
    try:
        x = int(round(float(v)))
    except (TypeError, ValueError):
        return None
    return max(-5, min(5, x))


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def parse_results(text: str, units: list[dict]) -> list[dict | None]:
    m = re.search(r"\{[\s\S]*\}", text or "")
    if not m:
        return [None] * len(units)
    try:
        obj = json.loads(m.group(0))
    except Exception:
        return [None] * len(units)
    res = obj.get("results") if isinstance(obj, dict) else obj
    by = {}
    for r in res or []:
        try:
            by[int(r.get("i"))] = r
        except Exception:
            pass
    out = []
    for i, u in enumerate(units):
        r = by.get(i)
        if r is None:
            out.append(None)
            continue
        q = str(r.get("quote") or "").strip()
        qn = _norm(q)
        quote = q if (len(qn) >= 12 and qn in _norm(u["text"])) else None
        try:
            hedge = round(max(0.0, min(1.0, float(r.get("hedge") or 0))), 2)
        except (TypeError, ValueError):
            hedge = None
        drv = r.get("drivers") or []
        if not isinstance(drv, list):
            drv = [drv]
        out.append({
            "text_hash": u["text_hash"], "pv": PROMPT_VERSION,
            "spot": _score(r.get("spot")), "outlook": _score(r.get("outlook")),
            "hedge": hedge, "drivers": [str(x).strip()[:40] for x in drv if str(x).strip()][:4],
            "quote": quote,
        })
    return out


# --------------------------------------------------------------------------
# Cache
# --------------------------------------------------------------------------
_cache_lock = threading.Lock()


def load_cache() -> dict:
    d = {}
    if CACHE.exists():
        with gzip.open(CACHE, "rt", encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("pv") == PROMPT_VERSION:
                    d[r["text_hash"]] = r
    return d


def append_cache(rows: list[dict]):
    with _cache_lock:
        with gzip.open(CACHE, "at", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------
def score_units(df: pd.DataFrame, provider: Provider, workers: int = 6,
                use_cache: bool = True, log_every: int = 25) -> dict:
    cache = load_cache() if use_cache else {}
    todo = df[~df.text_hash.isin(cache.keys())].drop_duplicates("text_hash")
    recs = todo.to_dict("records")
    # batch by segment so the header segment matches
    batches, cur = [], []
    for seg, grp in pd.DataFrame(recs).groupby("segment", sort=False) if recs else []:
        g = grp.to_dict("records")
        for k in range(0, len(g), BATCH):
            batches.append(g[k:k + BATCH])
    print(f"[score_v2] provider={provider.name} model={provider.model} todo={len(recs)} "
          f"batches={len(batches)} cached={len(cache)}", flush=True)
    done = failed = 0
    t0 = time.time()

    def run(b):
        txt = provider.chat(make_messages(b))
        res = parse_results(txt, b)
        miss = [u for u, r in zip(b, res) if r is None]
        if miss and len(b) > 1:  # retry missing units one by one
            for u in miss:
                try:
                    r1 = parse_results(provider.chat(make_messages([u])), [u])[0]
                except Exception:
                    r1 = None
                res[b.index(u)] = r1
        return [r for r in res if r]

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(run, b): b for b in batches}
        for n, f in enumerate(as_completed(futs), 1):
            try:
                rows = f.result()
                append_cache(rows)
                for r in rows:
                    cache[r["text_hash"]] = r
                done += len(rows)
                failed += len(futs[f]) - len(rows)
            except Exception as e:
                failed += len(futs[f])
                print(f"[score_v2] batch error: {e}", flush=True)
                if "auth failed" in str(e):
                    ex.shutdown(cancel_futures=True)
                    raise
            if n % log_every == 0 or n == len(batches):
                mins = max(1e-9, time.time() - t0) / 60
                eta = (len(batches) - n) * mins / n
                print(f"[score_v2] {n}/{len(batches)} batches, {done} units ok, {failed} failed, "
                      f"{done / mins:.0f} units/min, ETA {eta:.0f} min, cost~{provider.cost:.3f}", flush=True)
    return cache


def golden(provider: Provider, workers: int) -> dict:
    g = json.load(open(GOLDEN, encoding="utf-8"))
    units = pd.read_parquet(OUT / "units.parquet.gz")
    units = units.drop_duplicates("text_hash").set_index("text_hash")
    rows = []
    for it in g["items"]:
        u = units.loc[it["text_hash"]]
        rows.append({"text_hash": it["text_hash"], "segment": u["segment"], "text": u["text"]})
    cache = score_units(pd.DataFrame(rows), provider, workers=workers, use_cache=False)
    err, nulls_ok, n_null = [], 0, 0
    for it in g["items"]:
        r = cache.get(it["text_hash"]) or {}
        for k in ("spot", "outlook"):
            a, b = it[k], r.get(k)
            if a is None or b is None:
                n_null += 1
                nulls_ok += int(a is None and b is None)
            else:
                err.append(abs(a - b))
    mae = sum(err) / max(1, len(err))
    rep = {"prompt_version": PROMPT_VERSION, "model": provider.model, "n_pairs": len(err),
           "mae": round(mae, 3), "within_1": round(sum(e <= 1 for e in err) / max(1, len(err)), 3),
           "null_agreement": round(nulls_ok / max(1, n_null), 3), "gate_mae": 0.5,
           "pass": mae <= 0.5}
    print(json.dumps(rep, indent=1))
    return rep


def build_parquet():
    cache = load_cache()
    units = pd.read_parquet(OUT / "units.parquet.gz").drop_duplicates("text_hash")
    sc = pd.DataFrame(list(cache.values()))
    if sc.empty:
        return 0
    m = units.merge(sc, on="text_hash", how="inner")
    m["drivers"] = m["drivers"].apply(lambda x: json.dumps(x or []))
    m.to_parquet(SCORES, compression="gzip", index=False)
    print(f"[score_v2] wrote {len(m)} rows -> {SCORES}")
    return len(m)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", action="store_true")
    ap.add_argument("--since", default=None)
    ap.add_argument("--sources", nargs="*", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--provider", default=None)
    ap.add_argument("--parquet-only", action="store_true")
    a = ap.parse_args()
    if a.parquet_only:
        build_parquet()
        return 0
    prov = get_provider(a.provider)
    if a.golden:
        rep = golden(prov, a.workers)
        (OUT / "golden_v2_report.json").write_text(json.dumps(rep, indent=1))
        return 0 if rep["pass"] else 2
    units = pd.read_parquet(OUT / "units.parquet.gz")
    if a.since:
        units = units[units.issue_date >= a.since]
    if a.sources:
        units = units[units.source.isin(a.sources)]
    # newest first: the live site needs recent weeks before deep history
    units = units.sort_values("issue_date", ascending=False)
    if a.limit:
        units = units.head(a.limit)
    score_units(units, prov, workers=a.workers)
    build_parquet()
    print(f"[score_v2] cost~{prov.cost:.3f} USD")
    return 0


if __name__ == "__main__":
    sys.exit(main())
