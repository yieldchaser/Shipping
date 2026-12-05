"""Tests for kb/cloud: pack/unpack round trip on a small fake DuckDB, corruption detection, hf_store dry-run."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from kb.cloud import hf_store, pack as P, unpack as U  # noqa: E402


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture()
def fake_root(tmp_path):
    root = tmp_path / "src"
    state = root / "kb" / "state"
    (state / "vec").mkdir(parents=True)
    (state / "vec_v35").mkdir(parents=True)
    con = duckdb.connect(str(state / "kb.duckdb"), config={"memory_limit": "256MB", "threads": "1"})
    con.execute("CREATE TABLE t AS SELECT i AS a, repeat('x', 50) || i::VARCHAR AS b FROM range(20000) r(i)")
    con.close()
    (state / "ledger.sqlite").write_bytes(os.urandom(200_000))
    for n in P.VEC_REQUIRED:
        (state / "vec" / n).write_bytes(b'{"rows": 1}' if n == "meta.json" else os.urandom(50_000))
    for n in P.VEC_REQUIRED:  # vec_v35 has all files but meta says complete=false: must be skipped
        (state / "vec_v35" / n).write_bytes(b"{}" if n == "meta.json" else os.urandom(1000))
    (state / "vec_v35" / "meta.json").write_text('{"complete": false}')
    return root


def test_roundtrip_multi_part(fake_root, tmp_path):
    out = tmp_path / "pack"
    m = P.pack(fake_root, out, kb_through="2026-12-01", part_src_bytes=100_000)
    assert m["kb_through"] == "2026-12-01"
    files = {f["file"] for f in m["files"]}
    assert "kb/state/kb.duckdb" in files and "kb/state/vec/vec_fp16.npy" in files
    assert not any("vec_v35" in f for f in files)
    assert max(p["bytes"] for p in m["parts"]) < 1_900_000_000
    assert any(p["part"] >= 1 for p in m["parts"]), "expected the DB/ledger to split into several parts"
    dest = tmp_path / "dest"
    U.unpack(out, dest)
    for f in m["files"]:
        assert _sha(dest / f["file"]) == f["sha256"] == _sha(fake_root / f["file"])
    con = duckdb.connect(str(dest / "kb/state/kb.duckdb"), read_only=True)
    assert con.execute("SELECT count(*) FROM t").fetchone()[0] == 20000
    con.close()


def test_vec_v35_packed_when_complete(fake_root, tmp_path):
    (fake_root / "kb/state/vec_v35/meta.json").write_text('{"complete": true}')
    m = P.pack(fake_root, tmp_path / "pack")
    assert any("vec_v35" in f["file"] for f in m["files"])


def test_corrupt_part_detected_and_dest_untouched(fake_root, tmp_path):
    out = tmp_path / "pack"
    m = P.pack(fake_root, out)
    part = out / m["parts"][0]["name"]
    b = bytearray(part.read_bytes())
    b[len(b) // 2] ^= 0xFF
    part.write_bytes(bytes(b))
    dest = tmp_path / "dest"
    target = dest / m["parts"][0]["file"]
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old")
    with pytest.raises(U.PackError):
        U.unpack(out, dest)
    assert target.read_bytes() == b"old"
    assert not list(dest.rglob("*.unpack.tmp"))


def test_delete_parts_and_empty_file(tmp_path):
    root = tmp_path / "r"
    (root / "kb/state").mkdir(parents=True)
    (root / "kb/state/ledger.sqlite").write_bytes(b"")
    out = tmp_path / "pack"
    P.pack(root, out, items=["kb/state/ledger.sqlite"])
    U.unpack(out, tmp_path / "d", delete_parts=True)
    assert (tmp_path / "d/kb/state/ledger.sqlite").read_bytes() == b""
    assert not list(out.glob("*.zst"))


def test_hf_dry_run_needs_no_token(fake_root, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    out = tmp_path / "pack"
    P.pack(fake_root, out)
    assert hf_store.main(["push", "--pack-dir", str(out), "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "would upload current/manifest.json" in text
    assert hf_store.repo_id() == "yieldchaser/shipping-kb"


def test_hf_push_requires_token(fake_root, tmp_path, monkeypatch):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    out = tmp_path / "pack"
    P.pack(fake_root, out)
    with pytest.raises(SystemExit):
        hf_store.main(["push", "--pack-dir", str(out)])
