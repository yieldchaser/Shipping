"""Stage 8: incremental weekly automation (W1).

Scores only new (uncached) units, then re-aggregates + re-exports. Designed for
a cron entry; cache (scores.jsonl.gz) makes it resumable and cheap on repeat
runs — only units whose text_hash is absent get an LLM call.

Run:  python -m scripts.sentiment.run_weekly [--force]
Steps: score (incremental) -> aggregate -> track_record -> export.
"""
from __future__ import annotations

import argparse
import sys

from scripts.sentiment import aggregate, export, track_record
from scripts.sentiment.common import OUT


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    # 1. incremental scoring (cache skip)
    import pandas as pd
    from scripts.sentiment.score import score_units
    units = pd.read_parquet(OUT / "units.parquet.gz")
    scored = score_units(units, force=args.force)
    scored.to_parquet(OUT / "scores.parquet.gz", compression="gzip", index=False)
    print(f"step1 score: {len(scored)} scored rows")

    # 2. aggregate
    comps, mega = aggregate.build(scored)
    comps.to_parquet(OUT / "aggregated.parquet.gz", compression="gzip", index=False)
    mega.to_parquet(OUT / "aggregated_mega.parquet.gz", compression="gzip", index=False)
    print(f"step2 aggregate: {len(comps)} segment-week, {len(mega)} mega")

    # 3. track record
    tr, summary = track_record.build(scored)
    tr.to_parquet(OUT / "track_record.parquet.gz", compression="gzip", index=False)
    import json
    json.dump(summary, open(OUT / "track_record.json", "w", encoding="utf-8"),
              indent=2, ensure_ascii=False)
    print(f"step3 track_record: {len(tr)} rows")

    # 4. export
    payload = export.build(comps, mega, tr, scored)
    s = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    out_p = OUT.parent / "kb_site" / "sentiment.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(s, encoding="utf-8")
    print(f"step4 export: {len(s.encode('utf-8')):,} bytes -> {out_p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
