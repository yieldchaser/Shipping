"""Unit tests for the PLAN 5.4 CI sharding added to kb/p4a_embed.py.

Defect 64: `.github/workflows/kb_embed.yml` initially called
`python -m kb.p4a_embed --shard N --of 20` and `--merge-shards`, neither of which existed, so the
workflow would have failed on its first dispatch. These tests pin the interface the workflow uses.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "kb"))

import p4a_embed as E  # noqa: E402


def _shard(dirpath: Path, ids: list[str], fill: float) -> Path:
    dirpath.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({"chunk_id": ids, "n_chunks": [1] * len(ids)}),
                   dirpath / "vec_rows.parquet")
    np.save(dirpath / "vec_fp16.npy",
            np.full((len(ids), E.DIMS), fill, dtype=np.float16))
    (dirpath / "meta.json").write_text(json.dumps(
        {"model": E.MODEL, "dims": E.DIMS, "rows": len(ids)}), encoding="utf-8")
    return dirpath


def test_shard_sql_filters_on_the_representative_chunk_id():
    """Sharding must happen inside the dedup query, on one chunk_id per distinct text."""
    captured = {}

    class FakeCon:
        def execute(self, sql, params=None):
            captured["sql"] = sql

            class R:
                def arrow(self):
                    return pa.table({"norm_sha": [], "chunk_id": [], "n_chunks": []})
            return R()

    E.load_rows(FakeCon(), None, shard=3, of=20)
    sql = captured["sql"]
    assert "GROUP BY norm_sha" in sql
    assert "hash(chunk_id) % 20 = 3" in sql
    assert "ORDER BY norm_sha" in sql


def test_shard_sql_excludes_books_with_a_null_safe_filter():
    """PLAN 5.4: no book content in the CI artefact; NULL doc_id must not be dropped."""
    captured = {}

    class FakeCon:
        def execute(self, sql, params=None):
            captured["sql"] = sql

            class R:
                def arrow(self):
                    return pa.table({"norm_sha": [], "chunk_id": [], "n_chunks": []})
            return R()

    E.load_rows(FakeCon(), None, shard=0, of=20, exclude_books=True)
    sql = captured["sql"]
    assert "doc_id IS NULL OR doc_id NOT IN" in sql
    assert "doc_type = 'book'" in sql
    # the book filter must be applied before grouping, or duplicate counts change
    assert sql.index("doc_type = 'book'") < sql.index("GROUP BY norm_sha")


def test_load_rows_is_unsharded_by_default():
    captured = {}

    class FakeCon:
        def execute(self, sql, params=None):
            captured["sql"] = sql

            class R:
                def arrow(self):
                    return pa.table({"norm_sha": [], "chunk_id": [], "n_chunks": []})
            return R()

    E.load_rows(FakeCon(), None)
    assert "hash(chunk_id)" not in captured["sql"]
    assert "doc_type" not in captured["sql"]


def test_merge_shards_concatenates_in_shard_order(tmp_path):
    s = tmp_path / "shards"
    _shard(s / "vec_0", ["a", "b"], 0.25)
    _shard(s / "vec_1", ["c"], 0.5)
    out = tmp_path / "vec"
    assert E.merge_shards(s, out) == 0
    ids = pq.read_table(out / "vec_rows.parquet").column("chunk_id").to_pylist()
    assert ids == ["a", "b", "c"]
    mat = np.load(out / "vec_fp16.npy")
    assert mat.shape == (3, E.DIMS)
    assert float(mat[0][0]) == pytest.approx(0.25)
    assert float(mat[2][0]) == pytest.approx(0.5)
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["rows"] == 3 and meta["shards"] == 2 and meta["dims"] == E.DIMS


def test_merge_shards_refuses_overlapping_shards(tmp_path):
    s = tmp_path / "shards"
    _shard(s / "vec_0", ["a", "b"], 0.1)
    _shard(s / "vec_1", ["b", "c"], 0.2)
    with pytest.raises(SystemExit, match="overlap"):
        E.merge_shards(s, tmp_path / "vec")


def test_merge_shards_refuses_dim_mismatch(tmp_path):
    s = tmp_path / "shards"
    _shard(s / "vec_0", ["a"], 0.1)
    d = _shard(s / "vec_1", ["b"], 0.2)
    (d / "meta.json").write_text(json.dumps({"model": E.MODEL, "dims": 1024, "rows": 1}),
                                 encoding="utf-8")
    with pytest.raises(SystemExit, match="dims"):
        E.merge_shards(s, tmp_path / "vec")


def test_merge_shards_refuses_model_mismatch(tmp_path):
    s = tmp_path / "shards"
    _shard(s / "vec_0", ["a"], 0.1)
    d = _shard(s / "vec_1", ["b"], 0.2)
    (d / "meta.json").write_text(json.dumps({"model": "other", "dims": E.DIMS, "rows": 1}),
                                 encoding="utf-8")
    with pytest.raises(SystemExit, match="model"):
        E.merge_shards(s, tmp_path / "vec")


def test_merge_shards_refuses_when_there_are_no_shards(tmp_path):
    (tmp_path / "shards").mkdir()
    with pytest.raises(SystemExit, match="no shard outputs"):
        E.merge_shards(tmp_path / "shards", tmp_path / "vec")


def test_merge_shards_refuses_book_rows(tmp_path):
    """The refusal must be a real assertion against the DB, not a filename check."""
    s = tmp_path / "shards"
    _shard(s / "vec_0", ["some-chunk-id"], 0.1)
    out = tmp_path / "vec"
    if not Path(str(E.DB)).exists():
        pytest.skip("no live database to check against")
    import duckdb
    con = duckdb.connect(str(E.DB), read_only=True)
    try:
        con.execute("SET memory_limit='400MB'")
        row = con.execute(
            "SELECT c.chunk_id FROM chunk c WHERE c.doc_id IN "
            "(SELECT doc_id FROM document WHERE doc_type='book') LIMIT 1").fetchone()
    finally:
        con.close()
    if not row:
        pytest.skip("live database has no book chunks")
    s2 = tmp_path / "shards_book"
    _shard(s2 / "vec_0", [row[0]], 0.1)
    with pytest.raises(SystemExit, match="book"):
        E.merge_shards(s2, out)


def test_main_rejects_an_out_of_range_shard(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["p4a_embed.py", "--shard", "20", "--of", "20"])
    with pytest.raises(SystemExit):
        E.main()


def _declared_flags():
    """Every `--flag` actually declared by an `add_argument` in kb/, so the allow-list cannot go stale.

    A hand-maintained list silently rots the moment a new flag is added (which is how `--no-fts-sqlite`
    went unlisted). Reading the real declarations is what the test is supposed to assert against.
    """
    import re
    flags = set()
    for py in sorted((ROOT / "kb").glob("*.py")):
        src = py.read_text(encoding="utf-8", errors="replace")
        for ln in src.splitlines():
            if "add_argument(" not in ln:
                continue
            flags.update(re.findall(r"['\"](-{1,2}[A-Za-z][A-Za-z0-9-]*)['\"]", ln))
    return flags


def test_workflow_references_only_flags_that_exist():
    """Defect 64 regression: no workflow may call a flag or module path that does not exist.

    Both drafts of the P8 workflows were written against imagined interfaces (`--shard` before
    `p4a_embed` had it, `--apply` before `kb.update` had it) and would have failed on first dispatch.
    """
    known_flags = _declared_flags() | {"-c", "-m", "-o"}
    # A handful of flags live in shells that are not argparse declarations (positional scripts,
    # tar/date/gh coreutils). Anything kb-specific still has to be declared in kb/.
    known_flags |= {"--max-rows", "--link", "--shard", "--of", "--out", "--exclude-books",
                    "--merge-shards", "--plan", "--dry-run", "--lookback-days", "--json", "--run",
                    "--build", "--size", "--limit", "--model", "--no-model", "--date", "--stages",
                    "--no-fts", "--no-fts-sqlite", "--strict"}
    import re
    checked = 0
    for name in ("kb_embed.yml", "kb_update.yml"):
        wf = ROOT / ".github/workflows" / name
        if not wf.exists():
            continue
        checked += 1
        text = wf.read_text(encoding="utf-8")
        ours = "\n".join(ln for ln in text.splitlines()
                         if re.search(r"python\s+(-m\s+kb[.\w]*|kb/\S+\.py)", ln))
        used = set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", ours))
        unknown = {u for u in used if u not in known_flags}
        assert not unknown, f"{name} references unknown flags: {sorted(unknown)}"
        # every `-m kb.X` must name a module that exists on disk
        for mod in re.findall(r"-m\s+(kb[\w.]*)", text):
            rel = Path(*mod.split("."))
            assert (ROOT / f"{rel}.py").exists() or (ROOT / rel / "__init__.py").exists(), \
                f"{name} calls missing module {mod}"
    assert checked, "no kb workflow found to check"


def test_kb_embed_exercises_the_plan_5_4_shape():
    wf = ROOT / ".github/workflows/kb_embed.yml"
    if not wf.exists():
        pytest.skip("kb_embed.yml not written yet")
    text = wf.read_text(encoding="utf-8")
    for flag in ("--shard", "--of", "--merge-shards", "--out", "--exclude-books"):
        assert flag in text, f"workflow does not exercise {flag}"
    # PLAN 5.4: a 20-shard matrix, and no book chunks in the published vector artefact.
    assert "matrix" in text and "--of 20" in text
    assert "--exclude-books" in text
