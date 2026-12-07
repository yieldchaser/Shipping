"""Grounded narratives for the Fleet & Supply / Cargo & Macro / risk cards.

Evidence = recent broker statements and report summaries matching the
question's keywords (last 90 days, tier 1-3 desks, newest first, at most 14
excerpts). The model must answer only from the numbered excerpts and cite
them. Post-check: every number in the answer must appear in the cited
evidence, else that sentence is dropped; a card with no surviving verdict is
not published. Output: data/kb_site/ask_narratives.json.

Run: python -m scripts.intel.ask_llm   (provider as in scripts/sentiment/score_v2.py)
"""
from __future__ import annotations

import json
import re
import sys

import pandas as pd

from scripts.intel.ask import NARRATIVE_Q
from scripts.intel.common import SEG_LABEL, SITE, utc_now
from scripts.intel.pulse import load_units, _clean_text
from scripts.sentiment.score_v2 import get_providers

KEYS = {
    "s1-orderbook-dry": (["orderbook", "order book", "newbuilding", "deliveries", "fleet growth", "contracting"], ["capesize", "panamax", "supramax", "handysize", "sp"]),
    "s2-orderbook-tanker-gas": (["orderbook", "order book", "newbuilding", "deliveries", "fleet growth", "contracting"], ["vlcc", "suezmax", "aframax", "mr_clean", "lng", "vlgc", "sp"]),
    "s3-demolition": (["demolition", "recycling", "scrap", "ldt", "alang", "chittagong", "gadani"], ["demolition"]),
    "s4-sp-prices": (["second-hand", "secondhand", "resale", "sold", "en bloc", "prices", "values", "s&p"], ["sp"]),
    "s5-newbuild": (["newbuilding", "newbuild", "shipyard", "contracted", "newbuild price", "newbuilding price"], ["sp", "capesize", "panamax", "vlcc", "suezmax", "lng", "vlgc"]),
    "c1-iron-ore": (["iron ore", "ore", "brazil", "australia", "vale", "pilbara", "steel"], ["capesize"]),
    "c2-coal": (["coal", "indonesia", "newcastle", "thermal", "power"], ["supramax", "panamax", "capesize"]),
    "c3-grain": (["grain", "soy", "soybean", "corn", "wheat", "harvest", "ecsa", "us gulf"], ["panamax", "supramax"]),
    "c4-crude": (["crude", "opec", "exports", "barrels", "refinery", "china imports"], ["vlcc", "suezmax", "aframax"]),
    "c5-lng-cargo": (["lng", "cargo", "liquefaction", "regas", "storage", "europe", "asia"], ["lng"]),
    "r1-red-sea": (["red sea", "houthi", "suez", "hormuz", "cape of good hope", "diversion", "sanction"], ["vlcc", "suezmax", "aframax", "mr_clean", "container", "lng"]),
}

SYSTEM = ("You are a shipping market analyst. Answer ONLY from the numbered excerpts. "
          "Do not use outside knowledge, do not invent numbers, dates or names. "
          "Every point must end with the excerpt numbers it uses, e.g. [2][5]. "
          "Plain English, short sentences, no hype. Reply with json: "
          "{\"stance\": one of \"Constructive\",\"Neutral\",\"Cautious\",\"Mixed\", "
          "\"verdict\": one sentence (max 28 words), \"points\": [3 strings, max 35 words each], "
          "\"risk\": one sentence (max 30 words) naming the main counter-argument or null}")

_NUM = re.compile(r"(?<![A-Za-z])\d[\d,]*(?:\.\d+)?")


def _nums(s: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUM.findall(s or "")}


def evidence(qid: str, units: pd.DataFrame, cutoff: pd.Timestamp) -> list[dict]:
    kws, segs = KEYS[qid]
    rx = re.compile("|".join(re.escape(k) for k in kws), re.I)
    u = units[(units.published >= cutoff) & units.seg.isin(segs) & (units.tier <= 3)]
    u = u[u.text.str.contains(rx)]
    u = u.sort_values("published", ascending=False).drop_duplicates("text_hash")
    ev = []
    per_desk = {}
    for x in u.itertuples():
        if per_desk.get(x.desk, 0) >= 3:
            continue
        per_desk[x.desk] = per_desk.get(x.desk, 0) + 1
        ev.append({"desk": x.desk, "segment": SEG_LABEL.get(x.seg, x.seg),
                   "date": x.published.strftime("%Y-%m-%d"), "text": _clean_text(x.text)[:700]})
        if len(ev) >= 14:
            break
    return ev


def ground(text: str, cited: list[dict]) -> bool:
    allowed = set()
    for c in cited:
        allowed |= _nums(c["text"])
    return all(n in allowed for n in _nums(text) if len(n) > 1 or True) if text else False


def run():
    provs = get_providers(first="github")
    print("[ask_llm] providers: " + ", ".join(f"{p.name}:{p.model}" for p in provs))
    units = load_units()
    cutoff = units.published.max() - pd.Timedelta(days=90)
    p = SITE / "ask_narratives.json"
    prev = {}
    if p.exists():
        try:
            prev = json.loads(p.read_text(encoding="utf-8")).get("items", {})
        except Exception:
            prev = {}
    out = dict(prev)
    fresh = 0
    for qid, cat, seg, question in NARRATIVE_Q:
        ev = evidence(qid, units, cutoff)
        if len(ev) < 3:
            print(f"[ask_llm] {qid}: only {len(ev)} excerpts, skipped")
            continue
        body = "\n\n".join(f"[{i + 1}] {e['desk']} · {e['segment']} · {e['date']}\n{e['text']}" for i, e in enumerate(ev))
        msgs = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"Question: {question}\n\nExcerpts:\n{body}\n\nReturn json only."}]
        obj, errs = None, []
        for prov in list(provs):
            try:
                txt = prov.chat(msgs, max_tokens=900)
                obj = json.loads(re.search(r"\{[\s\S]*\}", txt).group(0))
                break
            except Exception as e:  # auth/quota/exhausted: fail over, and stop using a provider that failed
                errs.append(f"{prov.name}: {e}")
                if len(provs) > 1:
                    provs.remove(prov)
        if obj is None:
            print(f"[ask_llm] {qid}: failed {'; '.join(errs)} (keeping previous if present)")
            continue

        def keep(s):
            if not isinstance(s, str) or not s.strip():
                return None
            refs = [int(n) for n in re.findall(r"\[(\d+)\]", s) if 0 < int(n) <= len(ev)]
            cited = [ev[i - 1] for i in refs] or ev
            clean = re.sub(r"\s*\[\d+\]", "", s).strip()
            return (clean, sorted(set(refs))) if ground(clean, cited) else None

        pts, used = [], set()
        for p_txt in obj.get("points") or []:
            k = keep(p_txt)
            if k:
                pts.append(k[0])
                used |= set(k[1])
        v = keep(obj.get("verdict"))
        rk = keep(obj.get("risk"))
        if not v or len(pts) < 2:
            print(f"[ask_llm] {qid}: failed grounding check, keeping previous if present")
            continue
        used |= set(v[1])
        cites = [{"desk": ev[i - 1]["desk"], "segment": ev[i - 1]["segment"], "date": ev[i - 1]["date"],
                  "excerpt": ev[i - 1]["text"][:420]} for i in sorted(used)] or \
                [{"desk": e["desk"], "segment": e["segment"], "date": e["date"], "excerpt": e["text"][:420]} for e in ev[:3]]
        out[qid] = {"stance": obj.get("stance") if obj.get("stance") in ("Constructive", "Neutral", "Cautious", "Mixed") else "Neutral",
                    "verdict": v[0], "points": pts[:3], "risk": rk[0] if rk else None,
                    "citations": cites[:6], "as_of": ev[0]["date"], "n_evidence": len(ev)}
        fresh += 1
        print(f"[ask_llm] {qid}: ok ({len(ev)} excerpts, {len(cites)} cited)")
    p.write_text(json.dumps({"built_utc": utc_now(), "items": out}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[ask_llm] wrote {len(out)} narratives ({fresh} refreshed), cost~{sum(p.cost for p in provs):.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(run())
