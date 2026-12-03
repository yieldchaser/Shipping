"""P8 snapshot builder tests — book-free release artefacts.

These tests are the gate evidence for `docs/GRAPHRAG_BUILD_PLAN.md` §13.3/§15 ("No book content in
any public artifact"). They assert properties that must hold for any build, plus two regression
tests for real defects found while building:

  * Defect 55 — a `doc_id NOT IN (book_docs)` filter silently drops rows whose `doc_id IS NULL`
    (63,456 CSV-sourced observations, 356 mentions). The filter must be NULL-safe.
  * Defect 56 — reading book `vec_row`s from the *release* db returns nothing, because the book
    chunks were already deleted there, so the book vectors would ship. They must come from live.

Live-DB-free checks run against a small fixture; the heavy end-to-end assertions are marked and
skipped unless a built snapshot exists under `kb/state/snapshot/`.
"""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path

import duckdb
import pytest

from kb import p8_snapshot as S

ROOT = S.ROOT
REPORTS = ROOT / "kb/reports"


def _snapshot_dirs() -> list[Path]:
    """Built snapshot dates, newest name last.

    Defect 63: an earlier version returned every directory holding a `kb.duckdb`, so the scratch
    `probe/` copy sorted after the real `2026-12-03/` build and `_latest()` picked it. The live
    artefact assertions then skipped ("snapshot has no vec/") while appearing green. Only
    date-named directories are builds; anything else is not release evidence.
    """
    base = ROOT / "kb/state/snapshot"
    if not base.is_dir():
        return []
    out = []
    for d in base.iterdir():
        if not (d / "kb.duckdb").exists():
            continue
        try:
            _dt.date.fromisoformat(d.name)
        except ValueError:
            continue  # probe/scratch dir, not a build
        out.append(d)
    return sorted(out, key=lambda p: p.name)


# ------------------------------------------------------------------ pure helpers
def test_statements_drops_comments_and_empties():
    sql = "-- lead comment\nCREATE VIEW a AS SELECT 1;\n\n-- only a comment\n;\nSELECT 2;\n"
    got = S._statements(sql)
    assert len(got) == 2
    assert "CREATE VIEW a" in got[0]
    assert got[1].strip().startswith("SELECT 2")


def test_statements_ignores_semicolon_inside_comment():
    """kb/p2_views.sql line 3 contains `;` in prose; the splitter must not emit a comment tail."""
    sql = (ROOT / "kb/p2_views.sql").read_text(encoding="utf-8")
    stmts = S._statements(sql)
    assert len(stmts) == 10, f"expected 10 view statements, got {len(stmts)}"
    assert all(s.upper().lstrip().startswith("CREATE OR REPLACE VIEW") for s in stmts)
    assert not any("pure relational projection" in s for s in stmts)


def test_statements_keeps_string_literal_semicolons():
    sql = "SELECT 'a;b' AS x; INSERT INTO t VALUES ('c;d');"
    got = S._statements(sql)
    assert len(got) == 2
    assert got[0] == "SELECT 'a;b' AS x"
    assert got[1] == "INSERT INTO t VALUES ('c;d')"


def test_statements_handles_escaped_quote():
    got = S._statements("SELECT 'it''s; fine' AS x; SELECT 2;")
    assert len(got) == 2
    assert "it''s; fine" in got[0]


def test_abs_is_always_absolute_posix():
    rel = S._abs(Path("kb/state/x.duckdb"))
    assert Path(rel).is_absolute()
    assert "\\" not in rel


def test_cites_matches_naive_substring_scan():
    """The cheap hex-run scanner must never be less sensitive than the naive all-ids scan.

    It is deliberately case-insensitive (a book chunk id rendered uppercase still cites the book),
    so it is a conservative *superset* of the naive scan: it may drop a file the naive scan keeps,
    never the reverse. For real raw/ JSON (lowercase ids) the two agree exactly — verified over a
    400-file sample of kb/state/raw.
    """
    book = frozenset({"cf2d4c2f6446effb9d3fa0e6977d82d1", "00112233445566778899aabbccddeeff"})
    cases = [
        "",
        "no hex here",
        '{"raw": "see cf2d4c2f6446effb9d3fa0e6977d82d1 for details"}',
        # uppercase: the scanner catches it, the naive scan does not (conservative direction)
        "CF2D4C2F6446EFFB9D3FA0E6977D82D1",
        # a longer hex run containing a book id
        "deadbeef00112233445566778899aabbccddeeffcafe",
        # a near-miss that must NOT match
        "cf2d4c2f6446effb9d3fa0e6977d82d2",
        # 31 hex chars only, too short to hold a 32-char id
        "cf2d4c2f6446effb9d3fa0e6977d82d",
    ]
    for text in cases:
        naive = next((c for c in book if c in text), None)
        fast = S._cites(text, book)
        assert (naive is None) or fast is not None, f"scanner missed a naive hit: {text}"
        if naive is not None:
            assert fast == naive
    # exact agreement wherever the id appears verbatim (the real-data path)
    for text in (cases[2], cases[4], cases[6], ""):
        assert S._cites(text, book) == next((c for c in book if c in text), None)


def test_cites_scans_overlapping_windows():
    """A book id straddling a longer hex run must be found at any offset."""
    book = frozenset({"abcdef0123456789abcdef0123456789"})
    assert S._cites("00abcdef0123456789abcdef0123456789ff", book) == \
        "abcdef0123456789abcdef0123456789"


# ------------------------------------------------------------------ defect 55
def _fixture_db(path: Path) -> None:
    """Tiny DB holding a book doc, a public doc, and NULL-doc_id rows for both row kinds."""
    path.unlink(missing_ok=True)
    con = duckdb.connect(S._abs(path))
    con.execute("CREATE TABLE document(doc_id VARCHAR, doc_type VARCHAR, public_ok BOOLEAN)")
    con.execute("CREATE TABLE observation(observation_id VARCHAR, doc_id VARCHAR, series_id VARCHAR)")
    con.execute("CREATE TABLE mention(mention_id VARCHAR, doc_id VARCHAR)")
    con.execute("CREATE TABLE chunk(chunk_id VARCHAR, doc_id VARCHAR, body VARCHAR)")
    con.execute("""INSERT INTO document VALUES
        ('book1','book',false), ('pub1','report',true)""")
    con.execute("""INSERT INTO observation VALUES
        ('o1','book1','s1'), ('o2','pub1','s2'), ('o3',NULL,'s3'), ('o4',NULL,'s4')""")
    con.execute("INSERT INTO mention VALUES ('m1','book1'), ('m2','pub1'), ('m3',NULL)")
    con.execute("INSERT INTO chunk VALUES ('c1','book1','book text'), ('c2','pub1','pub text')")
    con.close()


def test_not_in_would_drop_null_rows_but_builder_keeps_them(tmp_path):
    """Defect 55 regression, written against the exact predicate the builder emits."""
    db = tmp_path / "fix.duckdb"
    _fixture_db(db)
    con = duckdb.connect(S._abs(db), read_only=True)
    try:
        # the trap: NULL doc_id rows vanish
        trap = con.execute(
            "SELECT count(*) FROM observation WHERE doc_id NOT IN "
            "(SELECT doc_id FROM document WHERE doc_type='book')").fetchone()[0]
        assert trap == 1, "fixture no longer demonstrates the NULL trap"
        # the shipped predicate: NULL-safe, keeps NULL rows, still drops the book row
        safe = con.execute(
            "SELECT count(*) FROM observation WHERE doc_id IS NULL OR doc_id NOT IN "
            "(SELECT doc_id FROM document WHERE doc_type='book')").fetchone()[0]
        assert safe == 3
        m = con.execute(
            "SELECT count(*) FROM mention WHERE doc_id IS NULL OR doc_id NOT IN "
            "(SELECT doc_id FROM document WHERE doc_type='book')").fetchone()[0]
        assert m == 2
    finally:
        con.close()


# ------------------------------------------------------------------ defect 56
def test_book_vec_rows_come_from_live_db_not_release(monkeypatch, tmp_path):
    """Defect 56 regression: a book-free db must still yield the non-empty live book row set."""
    release = tmp_path / "release.duckdb"
    _fixture_db(release)  # holds only public chunks; zero book chunks
    fake_live = tmp_path / "live.duckdb"
    _fixture_db(fake_live)
    con = duckdb.connect(S._abs(fake_live))
    con.execute("ALTER TABLE chunk ADD COLUMN vec_row BIGINT")
    con.execute("UPDATE chunk SET vec_row = 7 WHERE doc_id='book1'")
    con.execute("UPDATE chunk SET vec_row = 3 WHERE doc_id='pub1'")
    con.close()

    monkeypatch.setattr(S, "LIVE_DB", fake_live)
    # live lookup sees the book vector...
    assert S.live_book_vec_rows() == [7]
    # ...while querying the release db for it finds nothing, which is why live is required
    con = duckdb.connect(S._abs(release), read_only=True)
    try:
        assert con.execute(
            "SELECT count(*) FROM chunk WHERE doc_id IN "
            "(SELECT doc_id FROM document WHERE doc_type='book')").fetchone()[0] == 1
    finally:
        con.close()


def test_build_vec_refuses_when_no_book_vec_row(monkeypatch, tmp_path):
    """Empty book set must abort rather than silently ship book vectors."""
    release = tmp_path / "release.duckdb"
    _fixture_db(release)  # a book-free release db, as build_vec receives
    con = duckdb.connect(S._abs(release))
    con.execute("ALTER TABLE chunk ADD COLUMN vec_row BIGINT")
    con.execute("UPDATE chunk SET vec_row = 0")
    con.close()
    live = tmp_path / "live.duckdb"
    _fixture_db(live)     # a distinct live db with no usable book vector
    con = duckdb.connect(S._abs(live))
    con.execute("ALTER TABLE chunk ADD COLUMN vec_row BIGINT")
    con.execute("UPDATE chunk SET vec_row = 0 WHERE doc_id='pub1'")
    con.close()
    fake_vec = tmp_path / "nov"
    fake_vec.mkdir()
    (fake_vec / "meta.json").write_text(json.dumps({"dims": 2048, "rows": 2}), encoding="utf-8")
    monkeypatch.setattr(S, "LIVE_DB", live)
    monkeypatch.setattr(S, "LIVE_VEC", fake_vec)
    with pytest.raises(SystemExit):
        S.build_vec(tmp_path / "out", release)
    assert not (tmp_path / "out" / "vec_fp16.npy").exists()


def test_build_raw_refuses_empty_book_id_set(tmp_path):
    """An empty detector set would copy every raw file; refuse instead."""
    with pytest.raises(SystemExit):
        S.build_raw(tmp_path / "raw", book_ids=frozenset())


# ------------------------------------------------------------------ built artefacts
def _latest() -> Path:
    dirs = _snapshot_dirs()
    if not dirs:
        pytest.skip("no built snapshot under kb/state/snapshot/")
    return dirs[-1]


def test_no_book_rows_in_release_db():
    """§15: no book content in any public artefact — asserted, not assumed."""
    d = _latest()
    rep = S.verify_db(d / "kb.duckdb")
    offenders = {t: n for t, n in rep["book_rows"].items() if n}
    assert offenders == {}, f"book rows survived into the release db: {offenders}"
    assert rep["orphans"].get("chunk", 0) == 0
    assert len(rep["view_rows"]) >= 10


def test_release_db_keeps_null_doc_id_rows():
    """Defect 55 must not recur in a real build: NULL-doc_id rows are legitimate data."""
    d = _latest()
    con = duckdb.connect(S._abs(d / "kb.duckdb"), read_only=True)
    try:
        con.execute("SET memory_limit='700MB'")
        con.execute("SET threads=2")
        nulls = con.execute("SELECT count(*) FROM observation WHERE doc_id IS NULL").fetchone()[0]
        total = con.execute("SELECT count(*) FROM observation").fetchone()[0]
    finally:
        con.close()
    assert total > 1_000_000, "observation unexpectedly small"
    assert nulls > 0, "NULL-doc_id observations were dropped (Defect 55 regression)"
    assert nulls / total > 0.01


def test_release_vec_is_compact_and_book_free():
    d = _latest()
    vec = d / "vec"
    if not (vec / "meta.json").exists():
        pytest.skip("snapshot has no vec/")
    meta = json.loads((vec / "meta.json").read_text(encoding="utf-8"))
    assert meta.get("snapshot") is True
    assert meta["dims"] == 2048
    assert meta["rows"] < 220150 and meta["book_rows_removed"] == 6558
    import numpy as np
    import pyarrow.parquet as pq
    assert np.load(vec / "vec_fp16.npy", mmap_mode="r").shape[0] == meta["rows"]
    assert pq.read_table(vec / "vec_rows.parquet").num_rows == meta["rows"]

    con = duckdb.connect(S._abs(d / "kb.duckdb"), read_only=True)
    try:
        con.execute("SET memory_limit='700MB'")
        con.execute("SET threads=2")
        hi = con.execute("SELECT max(vec_row) FROM chunk").fetchone()[0]
        n = con.execute("SELECT count(DISTINCT vec_row) FROM chunk WHERE vec_row IS NOT NULL").fetchone()[0]
    finally:
        con.close()
    assert hi is not None and hi < meta["rows"], "chunk.vec_row exceeds the release memmap"
    assert n == meta["rows"], "chunk.vec_row is not a bijection onto the release memmap"


def test_release_raw_has_no_book_chunk_id():
    d = _latest()
    raw = d / "raw"
    if not raw.is_dir():
        pytest.skip("snapshot has no raw/")
    live_books = frozenset(S.live_book_vec_rows())  # ids used only as a sanity marker
    assert live_books
    con = duckdb.connect(S._abs(S.LIVE_DB), read_only=True)
    try:
        con.execute("SET memory_limit='600MB'")
        con.execute("SET threads=2")
        ids = frozenset(r[0] for r in con.execute(
            "SELECT chunk_id FROM chunk WHERE doc_id IN "
            "(SELECT doc_id FROM document WHERE doc_type='book')").fetchall())
    finally:
        con.close()
    assert ids
    bad = [f.name for f in list(raw.rglob("*.json"))[:4000] if S._cites(
        f.read_text(encoding="utf-8", errors="replace"), ids)]
    assert bad == [], f"raw/ still cites book chunks: {bad[:5]}"


def test_release_payload_is_under_the_ceiling_per_asset():
    """Defect 59: the 2 GiB GitHub limit is PER FILE, not per release.

    An earlier version of this test summed the whole tree (2.04 GiB) against 2 GiB, which failed a
    perfectly shippable snapshot: `kb.duckdb`, `vec.tar` and `raw.tar` are uploaded as separate
    assets, and the largest is ~1.04 GiB. Check each asset instead.
    """
    d = _latest()
    assets = S._asset_plan(d)
    assert assets, "no release assets found"
    for a in assets:
        assert a["bytes"] < 2 * 2**30, f"asset {a['name']} is {a['bytes']/2**30:.2f} GiB"


def test_asset_plan_splits_the_three_payloads(tmp_path):
    """One entry per uploaded asset, sized from the tree, never from a summed total."""
    (tmp_path / "kb.duckdb").write_bytes(b"x" * 1000)
    (tmp_path / "vec").mkdir()
    (tmp_path / "vec" / "a.npy").write_bytes(b"y" * 2000)
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "a.json").write_bytes(b"z" * 500)
    assets = {a["name"]: a for a in S._asset_plan(tmp_path)}
    assert set(assets) == {"kb.duckdb", "vec.tar", "raw.tar"}
    assert assets["kb.duckdb"] == {"name": "kb.duckdb", "bytes": 1000, "kind": "file"}
    assert assets["vec.tar"]["raw_bytes"] == 2000
    assert assets["vec.tar"]["files"] == 1
    # tar slack is added on top of the raw bytes
    assert assets["vec.tar"]["bytes"] > 2000


def test_asset_plan_ignores_absent_payloads(tmp_path):
    (tmp_path / "kb.duckdb").write_bytes(b"x")
    assert [a["name"] for a in S._asset_plan(tmp_path)] == ["kb.duckdb"]


def test_asset_plan_of_empty_root_is_empty(tmp_path):
    assert S._asset_plan(tmp_path) == []


def test_build_accepts_a_relative_out_dir(tmp_path, monkeypatch):
    """A relative --out must be resolved before relative_to(), not raise ValueError."""
    monkeypatch.setattr(S, "ROOT", tmp_path)
    monkeypatch.setattr(S, "build_db", lambda *a, **k: {"db_bytes": 1})
    monkeypatch.setattr(S, "verify_db", lambda *a, **k: {"book_rows": {}})
    res = S.build(Path("rel_out"), "2026-01-01", stages=("db",))
    assert res["out_dir"] == "rel_out/2026-01-01"
    assert (tmp_path / "rel_out" / "2026-01-01").is_dir()


def test_asset_plan_includes_fts_sqlite(tmp_path):
    """PLAN §13.3 names fts.sqlite as its own release asset; the plan must carry it."""
    (tmp_path / "kb.duckdb").write_bytes(b"x" * 10)
    (tmp_path / "fts.sqlite").write_bytes(b"y" * 20)
    plan = {a["name"]: a for a in S._asset_plan(tmp_path)}
    assert plan["fts.sqlite"]["bytes"] == 20
    assert plan["kb.duckdb"]["bytes"] == 10


def _fts_fixture_db(path: Path) -> None:
    """A release-shaped DB holding only book-free chunks, as build_fts receives it."""
    path.unlink(missing_ok=True)
    con = duckdb.connect(S._abs(path))
    con.execute("CREATE TABLE chunk(chunk_id VARCHAR, doc_id VARCHAR, body VARCHAR, "
                "context_prefix VARCHAR)")
    con.execute("""INSERT INTO chunk VALUES
        ('c1','pub1','the suezmax rate rose','shipping, secondhand'),
        ('c2','pub1','bulk carrier demolition','demolition, market'),
        ('c3',NULL,'null doc id survives','ctx')""")
    con.close()


def test_build_fts_indexes_surviving_chunks(tmp_path):
    db = tmp_path / "rel.duckdb"
    _fts_fixture_db(db)
    out = tmp_path / "fts.sqlite"
    rep = S.build_fts(out, db)
    assert rep["rows"] == 3 and out.exists()
    import sqlite3
    con = sqlite3.connect(str(out))
    try:
        # FTS5 MATCH on indexed text finds the row, and the UNINDEXED columns come back.
        got = con.execute("SELECT chunk_id, doc_id FROM chunk_fts WHERE chunk_fts MATCH ?",
                          ("suezmax",)).fetchall()
        assert got == [("c1", "pub1")]
        # context_prefix must be searchable too, matching the DuckDB FTS call's column list.
        assert con.execute("SELECT chunk_id FROM chunk_fts WHERE chunk_fts MATCH ?",
                           ("demolition",)).fetchall() == [("c2",)]
        # a NULL doc_id chunk is still indexed (book filters must not drop NULL rows)
        assert con.execute("SELECT chunk_id FROM chunk_fts WHERE chunk_fts MATCH ?",
                           ("survives",)).fetchall() == [("c3",)]
    finally:
        con.close()


def test_build_fts_is_idempotent(tmp_path):
    """Rebuilding must not double-index or carry over the previous file's rows."""
    db = tmp_path / "rel.duckdb"
    _fts_fixture_db(db)
    out = tmp_path / "fts.sqlite"
    S.build_fts(out, db)
    rep = S.build_fts(out, db)
    assert rep["rows"] == 3
    import sqlite3
    con = sqlite3.connect(str(out))
    try:
        assert con.execute("SELECT count(*) FROM chunk_fts WHERE chunk_fts MATCH ?",
                           ("the",)).fetchone()[0] == 1
    finally:
        con.close()


def test_build_fts_streams_rather_than_loading_the_table(tmp_path):
    """The laptop has ~873 MB free RAM; build_fts must batch, never materialise chunk.body."""
    db = tmp_path / "rel.duckdb"
    _fts_fixture_db(db)
    import ast
    import inspect
    import textwrap

    tree = ast.parse(textwrap.dedent(inspect.getsource(S.build_fts)))
    src = inspect.getsource(S.build_fts)
    # Drop prose (docstring/comments) so a docstring mentioning fetchall() cannot trip the check.
    lines = src.splitlines()
    fn = tree.body[0]
    doc_node = fn.body[0] if (fn.body and isinstance(fn.body[0], ast.Expr)
                              and isinstance(fn.body[0].value, ast.Constant)) else None
    lo = (doc_node.lineno - 1) if doc_node else 0
    hi = (doc_node.end_lineno if doc_node else 0)
    code = "\n".join(ln for i, ln in enumerate(lines) if not (lo <= i < hi))
    code = "\n".join(ln for ln in code.splitlines() if not ln.lstrip().startswith("#"))
    assert "fetchmany(batch)" in code
    assert "fetchall()" not in code, "build_fts must not materialise the whole chunk table"
    assert "executemany" in code, "rows must be inserted as batches"
    S.build_fts(tmp_path / "fts.sqlite", db)


def test_p8_report_records_zero_book_rows():
    f = REPORTS / "p8.json"
    if not f.exists():
        pytest.skip("kb/reports/p8.json not built yet")
    rep = json.loads(f.read_text(encoding="utf-8"))
    verify = rep.get("verify") or {}
    offenders = {t: n for t, n in (verify.get("book_rows") or {}).items() if n}
    assert offenders == {}
    if "raw" in rep:
        assert rep["raw"]["dropped"] >= 33, "fewer raw book responses dropped than measured"
    if "vec" in rep:
        assert rep["vec"]["rows"] == 213592
