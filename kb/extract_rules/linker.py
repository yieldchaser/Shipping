"""Entity linking for rule extraction: the same Aho-Corasick alias tagger P3 uses (kb/p3_tag.py).

`Linker.tag(text)` returns existing registry entity ids named in `text` (never invents ids). Built from a
DuckDB connection (ingest path) or from exported entity/alias parquet files (offline eval).
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from pathlib import Path

_KB = Path(os.environ.get("KB_DIR") or Path(__file__).resolve().parent.parent)
for _p in (str(_KB),):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import p3_tag as P3  # noqa: E402


class Linker:
    def __init__(self, con) -> None:
        pattern_by_id, self.pstats = P3.load_patterns(con)
        self.pattern_by_id = pattern_by_id
        self.attrs_by_eid: dict = {}
        self.imo_to_eid: dict = {}
        self.types: dict = {}
        for eid, typ, attrs in con.execute("SELECT entity_id, type, attrs FROM entity").fetchall():
            self.types[eid] = typ
            if eid.startswith("vessel:imo:"):
                a = json.loads(attrs) if attrs else {}
                self.attrs_by_eid[eid] = a
                self.imo_to_eid[str(a.get("imo") or eid.rsplit(":", 1)[-1])] = eid
        self.ac = P3.AhoCorasick()
        for pid, p in pattern_by_id.items():
            self.ac.add(p["norm"], pid)
        self.ac.build()
        self.stats: Counter = Counter()

    @classmethod
    def from_con(cls, con) -> "Linker":
        return cls(con)

    @classmethod
    def from_parquet(cls, directory: str) -> "Linker":
        import duckdb
        con = duckdb.connect()
        con.execute("SET memory_limit='256MB'; SET threads=1")
        d = Path(directory).as_posix()
        con.execute(f"CREATE TABLE entity AS SELECT entity_id,type,canonical_name,attrs,status FROM read_parquet('{d}/entity.parquet')")
        con.execute(f"CREATE TABLE alias AS SELECT alias,alias_norm,entity_id,source FROM read_parquet('{d}/alias.parquet')")
        try:
            return cls(con)
        finally:
            con.close()

    def tag(self, text: str) -> list[str]:
        return P3.tag_chunk(text or "", self.ac, self.pattern_by_id, self.attrs_by_eid, self.imo_to_eid, self.stats)

    def type_of(self, eid: str) -> str | None:
        return self.types.get(eid)
