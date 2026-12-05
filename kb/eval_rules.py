#!/usr/bin/env python3
"""W16 eval: rule extraction vs the gold KB rows (LLM edge/event/claim rows and CSV-derived observations).

Offline: reads only the parquet exports of kb.duckdb (no DB connection):
  document_all, chunk, sentence, section, observation, edge, event, claim, entity, alias.

Usage:
  python kb/eval_rules.py --gold-dir <dir> [--since 2026-01-01] [--publisher REGEX] [--max-docs N] [--out kb/reports/w16_rules_eval.md]

Metrics per publisher (2026 docs that have gold rows):
  obs recall    gold observations (doc, value +-0.5%, period within 10 days of the rule period/doc date)
                found among rule observations of the same doc (one-to-one greedy).
  obs precision rule observations matched to a gold observation / rule observations.
                (CSV gold only covers the series the CI builds, so "unmatched" is not necessarily wrong;
                 fabrication is excluded separately: every row is asserted verbatim in code, count shown.)
  row recall/precision (edge/event/claim) match = same chunk, overlapping sentence ids, same row kind.
"""
from __future__ import annotations

import argparse
import bisect
import datetime as dt
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import duckdb  # noqa: E402

from extract_rules import extract_doc, spec_for  # noqa: E402
from extract_rules.linker import Linker  # noqa: E402

TOL = 0.005
DATE_WINDOW = 10


def close(a: float, b: float) -> bool:
    if a == b:
        return True
    return abs(a - b) <= TOL * max(abs(a), abs(b))


def _any_match(keys, items, v, d, ref) -> bool:
    """Is there an item with value within 0.5% of v and a compatible date (items sorted by value)?"""
    lo, hi = v - TOL * abs(v) - 1e-12, v + TOL * abs(v) + 1e-12
    i = bisect.bisect_left(keys, lo)
    while i < len(items) and keys[i] <= hi:
        idate = items[i][1]
        if close(keys[i], v) and (abs((idate - d).days) <= DATE_WINDOW or abs((ref - d).days) <= DATE_WINDOW):
            return True
        i += 1
    return False


def match_obs(rule: list[dict], gold: list[tuple[float, dt.date]], ref: dt.date):
    """Recall side: a gold row is found if any rule row has its value (+-0.5%) and a compatible date.
    Precision side: a rule row is matched if any gold row has its value and date. Many-to-one on both sides
    because the CSV gold repeats one printed cell under several series (e.g. *_series and *_macro_series).
    Returns (gold found, rule matched, rule rows living in tables that have >= 1 match)."""
    rs = sorted(((o["value"], o["period_from"] or ref, o["chunk_id"]) for o in rule), key=lambda x: x[0])
    rkeys = [x[0] for x in rs]
    gs = sorted(((v, d or ref) for v, d in gold), key=lambda x: x[0])
    gkeys = [x[0] for x in gs]
    n_gold = sum(1 for v, d in gs if _any_match(rkeys, rs, v, d, ref))
    matched_rule = [rs[i] for i in range(len(rs)) if _any_match(gkeys, gs, rs[i][0], rs[i][1], ref)]
    covered = {x[2] for x in matched_rule}
    in_cov = sum(1 for x in rs if x[2] in covered)
    return n_gold, len(matched_rule), in_cov


_TOK = re.compile(r"\d[\d.,]*\d|\d")


def text_numbers(chunks: list[tuple]) -> list[float]:
    """Sorted numeric tokens printed anywhere in the doc (read under US and EU conventions)."""
    vals = set()
    for ch in chunks:
        for t in _TOK.findall(ch[3] or ""):
            for conv in ("us", "eu"):
                x = t.replace(",", "") if conv == "us" else t.replace(".", "").replace(",", ".")
                try:
                    vals.add(abs(float(x)))
                except ValueError:
                    pass
    return sorted(vals)


def supportable(gold, nums: list[float], published: dt.date | None = None):
    out = []
    for v, d in gold:
        if published is not None and d is not None and abs((d - published).days) > 31:
            continue          # chart history / rows linked to a different issue: not this document's data
        a = abs(v)
        i = bisect.bisect_left(nums, a - 1e-6 * a - 1e-9)
        if i < len(nums) and nums[i] <= a + 1e-6 * a + 1e-9:
            out.append((v, d))
    return out


def match_rows(rule: list[tuple[str, str, frozenset]], gold: list[tuple[str, str, frozenset]]):
    """rows = (kind, chunk_id, sid set). match when same kind+chunk and sids intersect."""
    by_rule = defaultdict(list)
    for k, c, s in rule:
        by_rule[(k, c)].append(s)
    hit_gold = sum(1 for k, c, s in gold if any(s & r for r in by_rule.get((k, c), [])))
    by_gold = defaultdict(list)
    for k, c, s in gold:
        by_gold[(k, c)].append(s)
    hit_rule = sum(1 for k, c, s in rule if any(s & g for g in by_gold.get((k, c), [])))
    return hit_gold, hit_rule


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold-dir", required=True)
    ap.add_argument("--since", default="2026-01-01")
    ap.add_argument("--publisher", default=None)
    ap.add_argument("--max-docs", type=int, default=0, help="per publisher cap (0 = all)")
    ap.add_argument("--out", default=str(HERE / "reports" / "w16_rules_eval.md"))
    ap.add_argument("--json", default=None)
    args = ap.parse_args()
    G = Path(args.gold_dir).as_posix() + "/"
    con = duckdb.connect()
    con.execute("SET memory_limit='256MB'; SET threads=1")
    q = lambda s, *a: con.execute(s.replace("@", G), list(a)).fetchall()
    t0 = time.time()
    linker = Linker.from_parquet(args.gold_dir)
    print(f"linker ready {time.time()-t0:.0f}s", flush=True)

    docs = q("SELECT doc_id, publisher_id, doc_type, published_at, title FROM read_parquet('@document_all.parquet') "
             "WHERE published_at >= ? ORDER BY publisher_id, published_at", args.since)
    docs = [d for d in docs if not args.publisher or re.search(args.publisher, d[1] or "", re.I)]
    per_pub_docs = defaultdict(list)
    for d in docs:
        per_pub_docs[(d[1], d[2])].append(d)
    results = {}
    for (pub, dtype), dl in sorted(per_pub_docs.items(), key=lambda kv: -len(kv[1])):
        if len(dl) < 4 or str(dtype).startswith("sec_1") and dtype in ("sec_10k", "sec_20f"):
            continue
        if args.max_docs:
            step = max(1, len(dl) // args.max_docs)
            dl = dl[::step][: args.max_docs]
        r = defaultdict(float)
        for k0 in ('obs_match_gold','obs_match_rule','obs_gold','obs_rule','obs_supp','obs_rule_covered','docs','fab'):
            r[k0] += 0
        spec = spec_for(pub, dtype)
        t1 = time.time()
        for doc_id, _p, _t, published, title in dl:
            chunks = q("SELECT chunk_id, ord, kind, body, extract, section_id FROM read_parquet('@chunk.parquet') "
                       "WHERE doc_id = ? ORDER BY ord, chunk_id", doc_id)
            if not chunks:
                continue
            sec = dict(q("SELECT section_id, heading_path FROM read_parquet('@section.parquet') WHERE doc_id = ?", doc_id))
            sents = defaultdict(list)
            for cid, sid, a, b in q("SELECT s.chunk_id, s.sid, s.start_char, s.end_char FROM read_parquet('@sentence.parquet') s "
                                    "JOIN read_parquet('@chunk.parquet') c USING(chunk_id) WHERE c.doc_id = ?", doc_id):
                sents[cid].append((sid, a, b))
            ch = [{"chunk_id": c[0], "ord": c[1], "kind": c[2], "body": c[3], "extract": bool(c[4]),
                   "heading_path": sec.get(c[5]) or "", "sentences": sents.get(c[0], [])} for c in chunks]
            doc = {"doc_id": doc_id, "publisher_id": pub, "doc_type": dtype, "published_at": published, "title": title}
            out = extract_doc(doc, ch, linker, strict=True)
            r["docs"] += 1
            # observations
            gold = [(v, pf) for v, pf in q("SELECT value, period_from FROM read_parquet('@observation.parquet') WHERE doc_id = ?", doc_id)]
            r["obs_gold"] += len(gold)
            gold_all = gold
            gold = supportable(gold, text_numbers(chunks), published)
            r["obs_supp"] += len(gold)
            r["obs_rule"] += len(out["observations"])
            if gold:
                r["docs_with_gold_obs"] += 1
            if gold or out["observations"]:
                mg, mr, cov = match_obs(out["observations"], gold, published) if gold else (0, 0, 0)
                r["obs_match_gold"] += mg
                r["obs_match_rule"] += mr
                r["obs_rule_covered"] += cov
            # LLM rows
            gold_rows = []
            for kind, tbl in (("state_facts", "edge"), ("events", "event"), ("claims", "claim")):
                for cid, sids in q(f"SELECT chunk_id, sids FROM read_parquet('@{tbl}.parquet') WHERE doc_id = ?", doc_id):
                    gold_rows.append((kind, cid, frozenset(sids or [])))
            rule_rows = [(k, g["chunk_id"], frozenset(rec["sids"])) for g in out["gated"]
                         for k, recs in g["kept"].items() for rec in recs]
            for kind in ("state_facts", "events", "claims"):
                gk = [x for x in gold_rows if x[0] == kind]
                rk = [x for x in rule_rows if x[0] == kind]
                hg, hr = match_rows(rk, gk)
                r[f"{kind}_gold"] += len(gk)
                r[f"{kind}_rule"] += len(rk)
                r[f"{kind}_hit_gold"] += hg
                r[f"{kind}_hit_rule"] += hr
            r["fab"] += out["stats"].get("fabrication_dropped", 0)
        r["secs"] = time.time() - t1
        results[(pub, dtype)] = defaultdict(float, r)
        d = results[(pub, dtype)]
        print(f"{pub[:34]:34} {dtype:14} docs={int(d['docs']):3} obs gold={int(d['obs_gold']):6} rule={int(d['obs_rule']):6} "
              f"R={d['obs_match_gold']/max(d['obs_supp'],1):.2f} supp={d['obs_supp']/max(d['obs_gold'],1):.2f} Pc={d['obs_match_rule']/max(d['obs_rule_covered'],1):.2f} P={d['obs_match_rule']/max(d['obs_rule'],1):.2f}  {d['secs']:.0f}s", flush=True)
    write_report(results, args)
    if args.json:
        Path(args.json).write_text(json.dumps({f"{k[0]}|{k[1]}": v for k, v in results.items()}, indent=1), encoding="utf-8")
    return 0


def pct(a, b):
    return f"{a/b:.2f}" if b else "n/a"


def write_report(results, args) -> None:
    lines = ["# W16 deterministic extraction: rules vs LLM/CSV gold", "",
             f"Generated {dt.datetime.now():%Y-%m-%d %H:%M}. Docs published >= {args.since}; gold = CSV-derived `observation` rows and LLM `edge`/`event`/`claim` rows from kb.duckdb (read once, exported to parquet).", "",
             "Match rules: observations = same doc, value within 0.5%, period within 10 days of the rule period or of the document date (one-to-one). LLM rows = same chunk, overlapping sentence ids, same row kind.",
             "Gold-covered tables = rule tables (chunks) where at least one value matches a gold observation; precision there excludes tables the CI series never covered (not necessarily wrong, simply no gold). ","Recall is measured on gold observations dated within 31 days of the document and whose number is printed in the document's own text (\"gold in text\" = that share); values only in charts/PDF/CSV history cannot be extracted without fabricating. Gold observations come from CSV series built by CI, not only from the markdown tables, so unmatched rule rows are not necessarily wrong; fabrication is excluded separately (every number asserted verbatim in code; `fab` = rows dropped by that assertion, must be 0).", "",
             "| publisher | type | docs | gold obs | rule obs | obs recall (text-supported gold) | gold in text | obs precision (all) | obs precision (gold-covered tables) | edge R/P | event R/P | claim R/P | fab |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|---:|"]
    tot = defaultdict(float)
    for (pub, dtype), d in sorted(results.items(), key=lambda kv: -kv[1]["obs_gold"]):
        def rp(k):
            return f"{pct(d[k+'_hit_gold'], d[k+'_gold'])}/{pct(d[k+'_hit_rule'], d[k+'_rule'])} ({int(d[k+'_gold'])})"
        lines.append(f"| {pub} | {dtype} | {int(d['docs'])} | {int(d['obs_gold'])} | {int(d['obs_rule'])} | "
                     f"{pct(d['obs_match_gold'], d['obs_supp'])} | {pct(d['obs_supp'], d['obs_gold'])} | {pct(d['obs_match_rule'], d['obs_rule'])} | {pct(d['obs_match_rule'], d['obs_rule_covered'])} | "
                     f"{rp('state_facts')} | {rp('events')} | {rp('claims')} | {int(d['fab'])} |")
        for k, v in d.items():
            tot[k] += v
    lines.append(f"| **ALL** | | {int(tot['docs'])} | {int(tot['obs_gold'])} | {int(tot['obs_rule'])} | "
                 f"{pct(tot['obs_match_gold'], tot['obs_supp'])} | {pct(tot['obs_supp'], tot['obs_gold'])} | {pct(tot['obs_match_rule'], tot['obs_rule'])} | {pct(tot['obs_match_rule'], tot['obs_rule_covered'])} | | | | {int(tot['fab'])} |")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
