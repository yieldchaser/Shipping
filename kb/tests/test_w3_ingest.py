"""Unit tests for kb/ingest_weekly.py (W3 incremental ingest driver).

Cover the pure per-doc phases without any live API: new-doc detection, document/section/chunk
rows, pack building, journal idempotency, and the p5 insert path with a stubbed gate. AMD keys
and network are never touched.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "kb"))

import ingest_weekly as IW  # noqa: E402
import p5_build as P  # noqa: E402

DDL = [
    "CREATE TABLE document (doc_id VARCHAR PRIMARY KEY, path VARCHAR UNIQUE NOT NULL, "
    "source_file VARCHAR, source_sha256 VARCHAR, publisher_id VARCHAR NOT NULL, "
    "doc_type VARCHAR NOT NULL, title VARCHAR, published_at DATE NOT NULL, date_source VARCHAR NOT NULL, "
    "period_from DATE, period_to DATE, company_id VARCHAR, public_ok BOOLEAN NOT NULL, "
    "frontmatter JSON, parser_version VARCHAR)",
    "CREATE TABLE section (section_id VARCHAR PRIMARY KEY, doc_id VARCHAR, ord INT, "
    "heading_path VARCHAR[], kind VARCHAR, sec_item VARCHAR, sha256 VARCHAR, tokens INT)",
    "CREATE TABLE chunk (chunk_id VARCHAR PRIMARY KEY, doc_id VARCHAR, section_id VARCHAR, ord INT, "
    "kind VARCHAR, context_prefix VARCHAR, body VARCHAR, tokens INT, sha256 VARCHAR, norm_sha VARCHAR, "
    "is_duplicate_of VARCHAR, entity_ids VARCHAR[], vec_row INT, extract BOOLEAN)",
    "CREATE TABLE sentence (chunk_id VARCHAR, sid INT, start_char INT, end_char INT, "
    "PRIMARY KEY (chunk_id, sid))",
    "CREATE TABLE entity (entity_id VARCHAR PRIMARY KEY, type VARCHAR, canonical_name VARCHAR, "
    "attrs JSON, status VARCHAR, created_by VARCHAR)",
    "CREATE TABLE alias (alias VARCHAR, alias_norm VARCHAR, entity_id VARCHAR, source VARCHAR, "
    "confidence FLOAT, merged_by VARCHAR, valid_from DATE, valid_to DATE, "
    "PRIMARY KEY (alias_norm, entity_id))",
    "CREATE TABLE transaction (txn_id VARCHAR PRIMARY KEY, kind VARCHAR, vessel_id VARCHAR, "
    "counterparties JSON, date_from DATE, date_to DATE, terms JSON, status VARCHAR)",
    "CREATE TABLE edge (edge_id VARCHAR PRIMARY KEY, type VARCHAR NOT NULL, src VARCHAR, dst VARCHAR, "
    "attrs_printed JSON, attrs JSON, valid_from DATE, valid_to DATE, published_at DATE NOT NULL, "
    "doc_id VARCHAR, chunk_id VARCHAR, sids INTEGER[], quote VARCHAR NOT NULL, extractor VARCHAR NOT NULL, "
    "confidence FLOAT, status VARCHAR)",
    "CREATE TABLE event (event_id VARCHAR PRIMARY KEY, type VARCHAR, summary VARCHAR, occurred_from DATE, "
    "occurred_to DATE, published_at DATE, location VARCHAR, magnitude_printed VARCHAR, doc_id VARCHAR, "
    "chunk_id VARCHAR, sids INTEGER[], quote VARCHAR NOT NULL, extractor VARCHAR, confidence FLOAT)",
    "CREATE TABLE event_role (event_id VARCHAR, role VARCHAR, entity_id VARCHAR)",
    "CREATE TABLE claim (claim_id VARCHAR PRIMARY KEY, kind VARCHAR, subject_ids VARCHAR[], "
    "text_printed VARCHAR, horizon VARCHAR, direction VARCHAR, published_at DATE, doc_id VARCHAR, "
    "chunk_id VARCHAR, sids INTEGER[], quote VARCHAR NOT NULL, extractor VARCHAR, confidence FLOAT)",
    "CREATE TABLE record_txn (record_kind VARCHAR NOT NULL, record_id VARCHAR NOT NULL, txn_id VARCHAR NOT NULL, "
    "chunk_id VARCHAR, via VARCHAR, days_apart INTEGER)",
]


@pytest.fixture()
def db(tmp_path):
    con = duckdb.connect(str(tmp_path / "kb.duckdb"))
    con.execute("SET memory_limit='500MB'")
    for stmt in DDL:
        con.execute(stmt)
    # one existing entity + alias so p3_tag has something to match
    con.execute("INSERT INTO entity VALUES ('vessel:imo:9744415','vessel','MV ARGO','{}','confirmed','test')")
    con.execute("INSERT INTO alias VALUES ('MV Argo','MV ARGO','vessel:imo:9744415','test',1.0,NULL,NULL,NULL)")
    con.execute("INSERT INTO transaction VALUES ('t:1','sale','vessel:imo:9744415','[]', "
                "DATE '2026-11-10', DATE '2026-11-10', '{}', 'reported')")
    con.commit()
    con.close()
    return tmp_path / "kb.duckdb"


def _make_md(base: Path, rel: str, body: str, fm: dict | None = None) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    fm = fm or {"title": "Weekly Report"}
    fmtext = "---\n" + "\n".join(f"{k}: {v}" for k, v in fm.items()) + "\n---\n"
    p.write_text(fmtext + body, encoding="utf-8")
    return p


# ------------------------------------------------------------------ detect_new
def test_detect_new_finds_only_in_scope_broker_docs(db, tmp_path, monkeypatch):
    base = tmp_path / "data" / "extracted" / "md"
    _make_md(base, "fearnleys/2026/fearnleys_2026_11_15.md",
             "The market is firm this week. Vessel MV ARGO was fixed at firm rates.\n",
             {"title": "Weekly", "issue_date": "2026-11-15"})
    # out-of-scope: under companies/ (SKIP_BROKER_TOP)
    _make_md(base, "companies/acme/2026/acme_10k.md", "Boring SEC content.\n",
             {"title": "10-K", "filing_date": "2026-11-16"})
    # out-of-scope: published before since
    _make_md(base, "baltic/2026/baltic_2026_10_01.md", "Old.\n",
             {"title": "Old", "issue_date": "2026-10-01"})

    monkeypatch.setattr(IW.P05, "INPUTS", [("broker", base)])
    monkeypatch.setattr(IW, "ROOT", tmp_path)
    con = duckdb.connect(str(db), read_only=True)
    try:
        docs = IW.detect_new(con, since="2026-11-07")
    finally:
        con.close()
    assert len(docs) == 1
    assert docs[0]["publisher_id"] == "Fearnleys"
    assert docs[0]["published_at"] == "2026-11-15"


def test_detect_new_skips_already_ingested(db, tmp_path, monkeypatch):
    base = tmp_path / "data" / "extracted" / "md"
    p = _make_md(base, "gibson/2026/gibson_2026_11_20.md", "Rates up.\n",
                 {"title": "Weekly", "issue_date": "2026-11-20"})
    doc_id = IW.P05.sha256_bytes(p.read_bytes())[:16]
    monkeypatch.setattr(IW.P05, "INPUTS", [("broker", base)])
    monkeypatch.setattr(IW, "ROOT", tmp_path)

    con = duckdb.connect(str(db))
    con.execute("INSERT INTO document VALUES (?,?,NULL,NULL,'Gibson Shipbrokers','broker_weekly',"
                "'Weekly', DATE '2026-11-20','frontmatter',NULL,NULL,NULL,TRUE,NULL,NULL)",
                [doc_id, "data/extracted/md/gibson/2026/gibson_2026_11_20.md"])
    con.commit()
    con.close()
    con = duckdb.connect(str(db), read_only=True)
    try:
        docs = IW.detect_new(con, since="2026-11-07")
    finally:
        con.close()
    assert docs == []


# ------------------------------------------------------------------ per-doc rows
def test_section_and_chunk_rows_roundtrip(db, tmp_path, monkeypatch):
    base = tmp_path / "data" / "extracted" / "md"
    _make_md(base, "breakwave/2026/breakwave_2026_11_14.md",
             "# Market\n\nFirm rates this week. Vessel MV ARGO fixed. Rates up again.\n",
             {"title": "Insight", "issue_date": "2026-11-14"})
    monkeypatch.setattr(IW.P05, "INPUTS", [("broker", base)])
    monkeypatch.setattr(IW, "ROOT", tmp_path)
    con = duckdb.connect(str(db))
    try:
        d = IW.detect_new(con, since="2026-11-07")[0]
        IW.insert_document(con, d)
        secs = IW.section_rows_for(d)
        assert secs and all(s["section_id"] for s in secs)
        IW.insert_sections(con, d["doc_id"], secs)
        first_by_norm = {}
        chunk_rows, sent_rows, stats = IW.chunk_rows_for(con, d, secs, first_by_norm)
        assert chunk_rows and stats["chunks"] == len(chunk_rows)
        # section_id column matches the chunk rows' section reference
        section_ids = {s["section_id"] for s in secs}
        for row in chunk_rows:
            assert row[2] in section_ids
        IW.insert_chunks(con, chunk_rows, sent_rows, {})
        n_chunk = con.execute("SELECT count(*) FROM chunk").fetchone()[0]
        n_sent = con.execute("SELECT count(*) FROM sentence").fetchone()[0]
        assert n_chunk == len(chunk_rows)
        assert n_sent == len(sent_rows)
    finally:
        con.close()


def test_chunk_dedup_by_norm_sha(db, tmp_path, monkeypatch):
    base = tmp_path / "data" / "extracted" / "md"
    _make_md(base, "fearnleys/2026/a.md", "# M\n\nFirm rates 1,000 dwt. MV ARGO.\n",
             {"title": "A", "issue_date": "2026-11-15"})
    _make_md(base, "fearnleys/2026/b.md", "# M\n\nFirm rates 1,000 dwt. MV ARGO.\n",
             {"title": "B", "issue_date": "2026-11-16"})
    monkeypatch.setattr(IW.P05, "INPUTS", [("broker", base)])
    monkeypatch.setattr(IW, "ROOT", tmp_path)
    con = duckdb.connect(str(db))
    try:
        da, db2 = IW.detect_new(con, since="2026-11-07")
        first_by_norm = {}
        sa = IW.section_rows_for(da)
        ca, _, _ = IW.chunk_rows_for(con, da, sa, first_by_norm)
        sb = IW.section_rows_for(db2)
        cb, _, st = IW.chunk_rows_for(con, db2, sb, first_by_norm)
        # second doc's chunks are all duplicates of the first
        assert st["dups"] > 0
        for row in cb:
            if row[12]:  # is_duplicate_of set
                assert row[13] is False  # extract=false
    finally:
        con.close()


# ------------------------------------------------------------------ pack scope
def test_pack_for_docs_splits_by_doc_and_bounds_chunks(db, tmp_path, monkeypatch):
    base = tmp_path / "data" / "extracted" / "md"
    _make_md(base, "fearnleys/2026/a.md",
             "# Market\n\nFirm rates. MV ARGO fixed at firm levels. Baltic surged.\n"
             "# Rates\n\nMore strength expected. Vessel MV ARGO again.\n",
             {"title": "A", "issue_date": "2026-11-15"})
    monkeypatch.setattr(IW.P05, "INPUTS", [("broker", base)])
    monkeypatch.setattr(IW, "ROOT", tmp_path)
    con = duckdb.connect(str(db))
    try:
        d = IW.detect_new(con, since="2026-11-07")[0]
        IW.insert_document(con, d)
        secs = IW.section_rows_for(d)
        IW.insert_sections(con, d["doc_id"], secs)
        first_by_norm = {}
        chunk_rows, sent_rows, _ = IW.chunk_rows_for(con, d, secs, first_by_norm)
        IW.insert_chunks(con, chunk_rows, sent_rows, {})
        # tag so scope picks chunks (entity_ids > 0)
        pattern_by_id, _ = IW.P3.load_patterns(con)
        ac = IW.P3.AhoCorasick()
        for pid, p in pattern_by_id.items():
            ac.add(p["norm"], pid)
        ac.build()
        tags = IW.tag_doc_chunks(con, chunk_rows, ac, pattern_by_id, {}, {})
        IW.insert_chunks(con, chunk_rows, sent_rows, tags)
        packs = IW.pack_for_docs(con, [d["doc_id"]])
        assert packs
        for p in packs:
            assert p["doc_id"] == d["doc_id"]
            assert len(p["chunk_ids"]) <= IW.P4P.PACK_MAX_CHUNKS
            assert p["tokens"] <= IW.P4P.PACK_MAX_TOKENS
    finally:
        con.close()


# ------------------------------------------------------------------ journal
def test_journal_idempotent_mark(db):
    con = duckdb.connect(str(db))
    con.execute(IW.JOURNAL_DDL)
    con.commit()
    try:
        IW.journal_mark(con, "abc123", "ok", counts={"chunks": 5, "claims": 2})
        assert IW.journal_done(con, "abc123") is True
        # overwrite with error -> not done
        IW.journal_mark(con, "abc123", "error", error="boom")
        assert IW.journal_done(con, "abc123") is False
        # re-mark ok -> done again, counts updated
        IW.journal_mark(con, "abc123", "ok", counts={"chunks": 9, "claims": 1})
        assert IW.journal_done(con, "abc123") is True
        r = con.execute("SELECT chunks, claims FROM ingest_journal WHERE doc_id='abc123'").fetchone()
        assert (r[0], r[1]) == (9, 1)
    finally:
        con.close()


def test_ingest_one_skips_extract_with_flag(db, tmp_path, monkeypatch):
    """ingest_one without extract writes document/section/chunk but no edge/event/claim."""
    base = tmp_path / "data" / "extracted" / "md"
    _make_md(base, "fearnleys/2026/a.md", "# M\n\nFirm rates. MV ARGO.\n",
             {"title": "A", "issue_date": "2026-11-15"})
    monkeypatch.setattr(IW.P05, "INPUTS", [("broker", base)])
    monkeypatch.setattr(IW, "ROOT", tmp_path)
    con = duckdb.connect(str(db))
    try:
        d = IW.detect_new(con, since="2026-11-07")[0]
        pattern_by_id, _ = IW.P3.load_patterns(con)
        ac = IW.P3.AhoCorasick()
        for pid, p in pattern_by_id.items():
            ac.add(p["norm"], pid)
        ac.build()
        res = IW.ingest_batch(con, [d], {}, ac, pattern_by_id, {}, {}, do_extract=False)
        counts = res["per_doc"][d["doc_id"]]
        assert counts["chunks"] > 0
        assert counts["claims"] == counts["events"] == counts["edges"] == 0
    finally:
        con.close()


# ------------------------------------------------------------------ insert_gated
def test_insert_gated_p5_path(db, tmp_path):
    """The p5 insert path (build_rows + DELETE/INSERT) works on a gated chunk row."""
    con = duckdb.connect(str(db))
    try:
        # seed a doc + chunk + sentence for the gated row to reference
        con.execute("INSERT INTO document VALUES ('d1','x.md',NULL,NULL,'Fearnleys','broker_weekly',"
                    "'W', DATE '2026-11-15','frontmatter',NULL,NULL,NULL,TRUE,NULL,NULL)")
        body = "MV ARGO sold for USD 26 M in January 2026. Delivery February 2026."
        con.execute("INSERT INTO chunk VALUES ('c1','d1','s1',0,'prose',NULL,?,17,'h','n',NULL,[],NULL,TRUE)",
                    [body])
        con.executemany("INSERT INTO sentence VALUES (?,?,?,?)",
                        [("c1", 0, 0, 42), ("c1", 1, 43, 68)])
        kept = {"state_facts": [{"type": "SOLD", "src": "vessel:imo:9744415", "dst": "company:new:acme",
                                 "attrs_printed": [{"key": "price", "value_as_printed": "USD 26 M"}],
                                 "valid_from_printed": "January 2026", "valid_to_printed": "January 2026",
                                 "chunk": "c1", "sids": [0], "confidence": 0.9}],
                "events": [], "claims": []}
        row = {"chunk_id": "c1", "doc_id": "d1", "published_at": "2026-11-15", "kept": kept,
               "new_entities_ok": {"company:new:acme": True},
               "new_names": {"company:new:acme": "ACME Shipping"}, "_pass": "p4c_w3"}
        ins = IW.insert_gated(con, [row])
        assert ins["edge"] == 1
        assert ins["provisioned"] == 1
        e = con.execute("SELECT type, src, dst, quote, extractor FROM edge").fetchone()
        assert e[0] == "SOLD" and e[1] == "vessel:imo:9744415"
        assert e[2] == "company:new:acme" and e[4] == "p4c_w3"
        # re-run is idempotent: same row count, no dup
        IW.insert_gated(con, [row])
        assert con.execute("SELECT count(*) FROM edge").fetchone()[0] == 1
        assert con.execute("SELECT count(*) FROM entity").fetchone()[0] == 2
    finally:
        con.close()


def test_insert_gated_drops_unresolved_entity(db, tmp_path):
    """A kept record whose entity ref cannot resolve is dropped and counted, never inserted."""
    con = duckdb.connect(str(db))
    try:
        con.execute("INSERT INTO document VALUES ('d2','y.md',NULL,NULL,'Baltic','broker_weekly',"
                    "'W', DATE '2026-11-16','frontmatter',NULL,NULL,NULL,TRUE,NULL,NULL)")
        body = "The index rose by 12.5% this month."
        con.execute("INSERT INTO chunk VALUES ('c2','d2','s1',0,'prose',NULL,?,9,'h','n',NULL,[],NULL,TRUE)",
                    [body])
        con.executemany("INSERT INTO sentence VALUES (?,?,?,?)",
                        [("c2", 0, 0, 14), ("c2", 1, 15, 33), ("c2", 2, 34, 46)])
        kept = {"state_facts": [], "events": [], "claims": [{"kind": "forecast",
                 "subjects": ["vessel:imo:9999999"], "direction": "up", "horizon_printed": "2027",
                 "chunk": "c2", "sids": [1], "confidence": 0.7}]}
        row = {"chunk_id": "c2", "doc_id": "d2", "published_at": "2026-11-16", "kept": kept,
               "new_entities_ok": {}, "new_names": {}}
        ins = IW.insert_gated(con, [row])
        assert ins["claim"] == 0
        assert con.execute("SELECT count(*) FROM claim").fetchone()[0] == 0
    finally:
        con.close()
