"""KB stats export: headline KB numbers + last-ingest date per publisher.

Output: data/kb_site/kb_stats.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kb.site_export import OUT, connect, counts, meta_block, validate_against, write_json


# pseudo-publisher labels that leak in via series.definition->>'source' when no
# document is attached; map them to a real name where every series stem is that
# publisher, else mark the folder unattributed (public repo: never books).
PSEUDO_PUBLISHER_NAMES = {
    "seabrokers": "Seabrokers",
    "hellenic": "Hellenic Shipping News",
    "drybulk": "Breakwave Advisors",
    # 'shipbrokers' buckets series from lion/ism/agora/intermodal — no single
    # publisher derivable, keep it tagged as an unattributed folder.
}
PSEUDO_FOLDER = {"shipbrokers"}


def _display_publisher(p: str) -> str:
    if p in PSEUDO_PUBLISHER_NAMES:
        return PSEUDO_PUBLISHER_NAMES[p]
    if p in PSEUDO_FOLDER:
        return f"(unattributed folder: {p})"
    return p


def build_stats() -> Path:
    con = connect()
    try:
        c = counts(con)
        # years covered (published years of documents)
        r = con.execute("select min(published_at), max(published_at) from document").fetchone()
        years = [r[0].year if r[0] else None, r[1].year if r[1] else None]
        # last ingest per publisher (public_ok only — books are private)
        last = con.execute("""
            select publisher_id, max(ingested_at)
            from document where public_ok group by 1
        """).fetchall()
        last_ingest = {_display_publisher(p): (d.isoformat() if hasattr(d, "isoformat") else str(d))
                       for p, d in last}
        # claims by kind
        kinds = con.execute("select kind, count(*) from claim group by 1 order by 2 desc").fetchall()
        # series by publisher (from observation join, public docs only)
        pub_series = con.execute("""
            select coalesce(d.publisher_id, s.definition->>'source', s.source_csv, '?') p,
                   count(distinct s.series_id) n
            from observation o
            join series s on s.series_id = o.series_id
            left join document d on d.doc_id = o.doc_id
            where d.public_ok or d.doc_id is null
            group by 1 order by 2 desc limit 30
        """).fetchall()
        pub_series = [[_display_publisher(p), n] for p, n in pub_series]

        meta = meta_block(con, source_counts=c)
        meta["publisher_note"] = ("books and non-public documents (doc_type='book', "
                                  "public_ok=False) are excluded from publisher lists")
        out = {
            "meta": meta,
            "counts": c,
            "years_covered": years,
            "claim_kinds": {k: n for k, n in kinds},
            "last_ingest_by_publisher": last_ingest,
            "series_by_publisher": pub_series,
        }
        path = OUT / "kb_stats.json"
        write_json(path, out)
        print(f"kb_stats: {c['documents']} docs, {c['observations']} obs, "
              f"{c['claims']} claims, years {years[0]}-{years[1]}, "
              f"{len(last_ingest)} publishers")
        return path
    finally:
        con.close()


def validate_stats() -> list[str]:
    path = OUT / "kb_stats.json"
    if not path.exists():
        return ["kb_stats.json missing"]
    obj = json.loads(path.read_text(encoding="utf-8"))
    return validate_against({"meta": {}, "counts": {"type": "dict", "required": True},
                             "years_covered": {"type": "array", "required": True},
                             "last_ingest_by_publisher": {"type": "dict"},
                             "series_by_publisher": {"type": "array"}}, obj)


if __name__ == "__main__":
    build_stats()
