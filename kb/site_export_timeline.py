"""Timeline export: the P6 time tree, per segment, with resolved citations.

Reads kb/state/p6/index.json (4810 nodes, 18 segments). Each node keeps its
sentences and their cite ids; the shared citation table at the top of the file
maps each cite id to a human-readable {publisher, title, date} resolved through
the KB database at build time.

Filler-node rule (documented in the meta block): a node is dropped when
  a) its summary is a "no evidence" note — matches `no ... appears|figure|data`
     (e.g. "No coal market or grain figure appears in the cited evidence ."), or
  b) every one of its sentences has no digit AND no citation (nothing concrete).

Cites are resolved:
    obs:<n>      -> observation join series (series name, period) + doc publisher/date
    chunk:<hash> -> chunk body + doc publisher/title/date
    claim:c:<id> -> claim text_printed + publisher/date
    event:ev:<id>-> event summary/type + publisher/date
A cite that fails to resolve is dropped from the sentence but the sentence itself
is kept only if it still has at least one resolved cite.

Output:
    data/kb_site/timeline.json                index + shared citation table
    data/kb_site/timeline/<segment>.json      per-segment shards
The single-file gzip target is < 2 MB (schema_version 1.0.0).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.site_export import (OUT, P6_INDEX, connect, kb_through, load_p6, meta_block,
                            validate_against, write_json, gz_size_mb)

_ND = "no evidence note: matches 'no ... appears/figure/data'"

NO_EVIDENCE = re.compile(r"\bno\b.{0,50}\b(?:appears|figure|data|coverage|information)\b", re.I)


def _resolve_cites(con, ids: set[str]) -> dict[str, dict]:
    """Map cite id -> {kind, publisher, title, date, text}. Deterministic."""
    out: dict[str, dict] = {}
    obs, chunks, claims, events = [], [], [], []
    for cid in ids:
        if cid.startswith("obs:"):
            obs.append(int(cid.split(":", 1)[1]))
        elif cid.startswith("chunk:"):
            chunks.append(cid.split(":", 1)[1])
        elif cid.startswith("claim:"):
            claims.append(cid.split(":", 2)[2])
        elif cid.startswith("event:"):
            events.append(cid.split(":", 2)[2])

    CHUNK = 500
    for i in range(0, len(obs), CHUNK):
        part = obs[i:i + CHUNK]
        rows = con.execute("""
            select o.obs_id, s.name, o.value, o.unit, o.period_from,
                   d.publisher_id, d.title, d.published_at
            from observation o
            join series s on s.series_id = o.series_id
            left join document d on d.doc_id = o.doc_id
            where o.obs_id in (select unnest(?::BIGINT[]))
              and (d.public_ok or d.doc_id is null)
        """, [part]).fetchall()
        for oid, sname, val, unit, pf, pub, title, date in rows:
            out[f"obs:{oid}"] = {
                "kind": "obs",
                "publisher": pub or None,
                "title": title or None,
                "date": (date or pf).isoformat() if (date or pf) else None,
                "text": f"{sname}: {val} {unit or ''}".strip(),
            }
    for i in range(0, len(chunks), CHUNK):
        part = chunks[i:i + CHUNK]
        rows = con.execute("""
            select c.chunk_id, c.body, d.publisher_id, d.title, d.published_at
            from chunk c left join document d on d.doc_id = c.doc_id
            where c.chunk_id in (select unnest(?))
              and (d.public_ok or d.doc_id is null)
        """, [part]).fetchall()
        for cid, body, pub, title, date in rows:
            out[f"chunk:{cid}"] = {
                "kind": "chunk",
                "publisher": pub or None,
                "title": title or None,
                "date": date.isoformat() if date else None,
                "text": " ".join((body or "").split())[:600],
            }
    for i in range(0, len(claims), CHUNK):
        part = claims[i:i + CHUNK]
        rows = con.execute("""
            select c.claim_id, c.text_printed, c.kind, c.published_at,
                   d.publisher_id, d.title
            from claim c left join document d on d.doc_id = c.doc_id
            where c.claim_id in (select unnest(?))
              and (d.public_ok or d.doc_id is null)
        """, [part]).fetchall()
        for cid, text, kind, date, pub, title in rows:
            out[f"claim:{cid}"] = {
                "kind": "claim",
                "publisher": pub or None,
                "title": title or None,
                "date": date.isoformat() if date else None,
                "text": " ".join((text or "").split())[:600],
            }
    for i in range(0, len(events), CHUNK):
        part = events[i:i + CHUNK]
        rows = con.execute("""
            select e.event_id, e.summary, e.type, e.occurred_from,
                   d.publisher_id, d.title, d.published_at
            from event e left join document d on d.doc_id = e.doc_id
            where e.event_id in (select unnest(?))
              and (d.public_ok or d.doc_id is null)
        """, [part]).fetchall()
        for eid, summary, kind, occ, pub, title, date in rows:
            out[f"event:{eid}"] = {
                "kind": "event",
                "publisher": pub or None,
                "title": title or None,
                "date": (date or occ).isoformat() if (date or occ) else None,
                "text": f"{kind}: {' '.join((summary or '').split())[:300]}",
            }
    return out


def _node_is_filler(v: dict) -> bool:
    if NO_EVIDENCE.search(v.get("summary", "")):
        return True
    sents = v.get("sentences") or []
    if sents and all(not re.search(r"\d", s.get("sentence", "")) and not s.get("cites")
                     for s in sents):
        return True
    return False


def build_timeline() -> Path:
    idx = load_p6()
    con = connect()
    try:
        all_cites: set[str] = set()
        for v in idx.values():
            for s in v.get("sentences", []):
                all_cites.update(s.get("cites") or [])
        cite_map = _resolve_cites(con, all_cites)

        # collect kept nodes per segment
        per_seg: dict[str, list[dict]] = {}
        dropped_a = dropped_b = 0
        for nid, v in idx.items():
            if NO_EVIDENCE.search(v.get("summary", "")):
                dropped_a += 1
                continue
            sents = v.get("sentences") or []
            if sents and all(not re.search(r"\d", s.get("sentence", "")) and not s.get("cites")
                             for s in sents):
                dropped_b += 1
                continue
            clean = []
            for s in sents:
                kept = [c for c in (s.get("cites") or []) if c in cite_map]
                if kept:
                    clean.append({"sentence": s["sentence"], "cites": kept})
            if not clean:
                continue
            per_seg.setdefault(v["segment"], []).append({
                "node": nid,
                "grain": v["grain"],
                "period": v["period"],
                "sentences": clean,
            })

        # order nodes chronologically
        def _key(n):
            p = n["period"]
            m = re.match(r"(\d{4})(?:-(\d{1,2}))?(?:-Q(\d))?", p)
            return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))

        for seg in per_seg:
            per_seg[seg].sort(key=_key)

        meta = meta_block(con, source_counts={
            "p6_nodes": len(idx), "p6_kept": sum(len(v) for v in per_seg.values()),
            "p6_dropped_no_evidence": dropped_a, "p6_dropped_no_digit_no_cite": dropped_b,
            "p6_segments": len(per_seg), "cite_ids": len(cite_map),
        })
        meta["filler_rule"] = (
            "drop nodes whose summary is a 'no evidence' note (no ... appears/figure/data), "
            "or where every sentence has no digit AND no citation")
        meta["segments"] = sorted(per_seg)

        # write per-segment shards (nodes only; citations live in the index)
        shard_dir = OUT / "timeline"
        shard_dir.mkdir(parents=True, exist_ok=True)
        for seg, nodes in per_seg.items():
            write_json(shard_dir / f"{seg}.json", {
                "meta": {**meta, "segment": seg, "nodes": len(nodes)},
                "nodes": nodes,
            })

        index = {
            "meta": meta,
            "citations": {cid: cite_map[cid] for cid in sorted(cite_map)},
            "segments": {
                seg: {"file": f"timeline/{seg}.json", "nodes": len(per_seg[seg])}
                for seg in sorted(per_seg)
            },
        }
        out_path = OUT / "timeline.json"
        write_json(out_path, index)
        print(f"timeline.json: {len(cite_map)} citations, "
              f"{sum(len(v) for v in per_seg.values())} kept nodes across {len(per_seg)} segments, "
              f"{gz_size_mb(out_path):.2f} MB gz")
        return out_path
    finally:
        con.close()


def validate_timeline() -> list[str]:
    idx_path = OUT / "timeline.json"
    if not idx_path.exists():
        return ["timeline.json missing"]
    obj = json.loads(idx_path.read_text(encoding="utf-8"))
    errs = validate_against({"meta": {}, "citations": {"type": "dict", "required": True},
                             "segments": {"type": "dict", "required": True}}, obj)
    if gz_size_mb(idx_path) > 2.0:
        errs.append(f"timeline.json gz {gz_size_mb(idx_path):.2f} MB > 2 MB")
    return errs


if __name__ == "__main__":
    build_timeline()
