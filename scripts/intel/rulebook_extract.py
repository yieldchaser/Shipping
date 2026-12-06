"""Extract testable cycle-timing rules from the reference books in the private
knowledge base (kb/state/_t6/kb.duckdb).

Each rule is paraphrased by the model in its own words (no quotations, the
books stay private) and mapped onto a fixed vocabulary of indicators the site
can measure, so scripts/intel/rulebook.py can backtest it against 1999-2026
data. Output: data/sentiment/rulebook_raw.jsonl.gz (one line per passage).

Run locally (needs the KB file and an LLM key):
    python -m scripts.intel.rulebook_extract [--kb PATH] [--limit N] [--workers 4]
    python -m scripts.intel.rulebook_extract --scrub-only   # re-check every rule against the whole library
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from scripts.sentiment.score_v2 import get_provider

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "data" / "sentiment" / "rulebook_raw.jsonl.gz"
DEFAULT_KB = REPO.parent.parent.parent / "kb" / "state" / "_t6" / "kb.duckdb"  # main checkout when run from a worktree
PV = "rb2"

SKIP = ("Atlas", "Civilization", "Types of Ships")
RX = re.compile(r"(cycle|cyclical|trough|peak|buy(ing)? (ships|vessels|tonnage)|sell(ing)? (ships|vessels)|second-?hand "
                r"(price|value)|newbuilding (price|order)|order(ing)? (ships|new)|asset play|timing|contrarian|"
                r"demolition|scrapp|orderbook|boom|slump|recession|freight rate)", re.I)

INDICATORS = {
    "freight_rate_level": "current earnings / freight rates vs their history",
    "rate_momentum": "direction of freight rates over recent months",
    "secondhand_price_level": "second-hand ship prices vs their history",
    "asset_price_vs_earnings": "ship prices relative to what the ship currently earns",
    "newbuild_vs_secondhand": "second-hand prices relative to newbuilding prices",
    "time_charter_vs_spot": "period (time-charter) rates relative to spot rates",
    "ffa_curve": "forward freight curve shape",
    "orderbook": "orderbook size relative to the fleet / ordering activity",
    "demolition": "scrapping activity / scrap prices",
    "market_sentiment": "optimism or pessimism of market participants",
    "investor_flows": "investment and financing flows into shipping",
    "demand_growth": "seaborne trade / cargo demand growth",
    "other": "anything else",
}
CONDITIONS = ["very_low", "low", "high", "very_high", "rising", "falling", "above", "below", "extreme_optimism",
              "extreme_pessimism", "other"]
ACTIONS = ["buy_ships", "sell_ships", "order_newbuilding", "avoid_ordering", "charter_in_long", "charter_out_long",
           "stay_spot", "scrap_old_ships", "expect_rates_up", "expect_rates_down", "other"]

SYSTEM = ("You read passages from shipping economics and shipping finance books and extract RULES about market timing "
          "and investment decisions (when to buy, sell, order, charter, scrap, or what usually happens next in the cycle). "
          "Only extract rules the passage actually states or clearly implies. Write each rule in your OWN words (max 30 "
          "words); never copy sentences. If the passage has no such rule, return an empty list. Reply with json: "
          "{\"rules\": [{\"rule\": str, \"indicator\": one of " + json.dumps(list(INDICATORS)) +
          ", \"condition\": one of " + json.dumps(CONDITIONS) + ", \"action\": one of " + json.dumps(ACTIONS) +
          ", \"kind\": \"advice\" (what a smart investor should do) | \"pattern\" (what the market usually does next) | \"herd\" (what most owners/investors typically do, often the mistake the book warns about), \"horizon\": \"short\"|\"medium\"|\"long\"|null, \"strength\": 1-3 (3 = stated as a general law), "
          "\"why\": max 25 words in your own words}]}")


def passages(kb: Path, limit: int | None):
    import duckdb
    c = duckdb.connect(str(kb), read_only=True)
    rows = c.execute("""select d.title, ch.chunk_id, coalesce(ch.context_prefix,''), ch.body
                        from chunk ch join document d using(doc_id)
                        where d.doc_type='book' and ch.is_duplicate_of is null""").fetchall()
    out = []
    for title, cid, ctx, body in rows:
        if any(s in title for s in SKIP) or not body:
            continue
        hits = len(RX.findall(body))
        need = 2 if "Shipping Man" in title else 4
        if hits >= need:
            out.append({"title": title, "chunk_id": cid, "ctx": ctx[:200], "body": body[:6000], "hits": hits})
    out.sort(key=lambda x: -x["hits"])
    return out[:limit] if limit else out


def done_ids() -> set:
    if not OUT.exists():
        return set()
    ids = set()
    try:
        with gzip.open(OUT, "rt", encoding="utf-8") as f:
            for l in f:
                if l.strip():
                    ids.add(json.loads(l)["chunk_id"])
    except (EOFError, json.JSONDecodeError):
        pass  # a killed run leaves a truncated final gzip member
    return ids


def extract_one(prov, p):
    msg = [{"role": "system", "content": SYSTEM},
           {"role": "user", "content": f"Book: {p['title']}\nSection: {p['ctx']}\n\nPassage:\n{p['body']}"}]
    txt = prov.chat(msg, max_tokens=1400)
    try:
        rules = json.loads(txt).get("rules") or []
    except Exception:
        m = re.search(r"\{.*\}", txt, re.S)
        rules = json.loads(m.group(0)).get("rules", []) if m else []
    clean = []
    body_l = p["body"].lower()
    for r in rules:
        if not isinstance(r, dict) or not r.get("rule"):
            continue
        txt_r = str(r["rule"]).strip()
        # paraphrase guard: drop rules that copy 8+ consecutive words from the book
        w = re.findall(r"[a-z']+", txt_r.lower())
        if any(" ".join(w[i:i + 8]) in body_l for i in range(max(0, len(w) - 7))):
            continue
        clean.append({"rule": txt_r[:240], "indicator": r.get("indicator") if r.get("indicator") in INDICATORS else "other",
                      "condition": r.get("condition") if r.get("condition") in CONDITIONS else "other",
                      "action": r.get("action") if r.get("action") in ACTIONS else "other",
                      "kind": r.get("kind") if r.get("kind") in ("advice", "pattern", "herd") else "pattern",
                      "horizon": r.get("horizon"), "strength": r.get("strength"),
                      "why": str(r.get("why") or "")[:200]})
    return {"chunk_id": p["chunk_id"], "title": p["title"], "pv": PV, "rules": clean}


def _grams(text: str, n: int) -> set:
    w = re.findall(r"[a-z']+", (text or "").lower())
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def scrub(kb: Path, n: int = 8) -> None:
    """Drop every extracted rule or reason that shares an n-word run with ANY book in the KB.

    The per-passage guard in extract_one only sees the passage the rule came from; the same
    sentence can appear elsewhere in the library. Run after extraction, before publishing."""
    import duckdb
    c = duckdb.connect(str(kb), read_only=True)
    book = set()
    for (b,) in c.execute("select ch.body from chunk ch join document d using(doc_id) "
                          "where d.doc_type='book'").fetchall():
        book |= {hash(g) for g in _grams(b, n)}
    recs, dropped, cleared = [], 0, 0
    with gzip.open(OUT, "rt", encoding="utf-8") as f:
        for l in f:
            if not l.strip():
                continue
            r = json.loads(l)
            keep = []
            for x in r.get("rules") or []:
                if any(hash(g) in book for g in _grams(x.get("rule"), n)):
                    dropped += 1
                    continue
                if any(hash(g) in book for g in _grams(x.get("why"), n)):
                    x["why"] = ""
                    cleared += 1
                keep.append(x)
            r["rules"] = keep
            recs.append(r)
    tmp = OUT.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(OUT)
    print(f"[rulebook] scrub: dropped {dropped} rules, cleared {cleared} reasons ({n}-word overlap with any book)")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--kb", default=str(DEFAULT_KB))
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--provider")
    ap.add_argument("--scrub-only", action="store_true", help="only re-run the library-wide paraphrase scrub")
    a = ap.parse_args(argv)
    kb = Path(a.kb)
    if not kb.exists():
        sys.exit(f"KB not found: {kb}")
    if a.scrub_only:
        scrub(kb)
        return
    ps = passages(kb, a.limit)
    seen = done_ids()
    todo = [p for p in ps if p["chunk_id"] not in seen]
    print(f"[rulebook] {len(ps)} candidate passages, {len(todo)} to extract", flush=True)
    prov = get_provider(a.provider)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with ThreadPoolExecutor(a.workers) as ex, gzip.open(OUT, "at", encoding="utf-8") as f:
        futs = {ex.submit(extract_one, prov, p): p for p in todo}
        for fu in as_completed(futs):
            try:
                rec = fu.result()
            except Exception as e:
                print(f"[rulebook] fail {futs[fu]['chunk_id']}: {e}", flush=True)
                continue
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            n += 1
            if n % 20 == 0:
                print(f"[rulebook] {n}/{len(todo)} done, cost~{prov.cost:.3f}", flush=True)
    print(f"[rulebook] finished {n}, cost~{prov.cost:.3f}")
    scrub(kb)


if __name__ == "__main__":
    main()
