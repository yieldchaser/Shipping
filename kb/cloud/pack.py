"""Pack the KB state into zstd-compressed parts with a manifest.json.

Every source file is streamed (never held in RAM) and cut into slices of at most PART_SRC_BYTES
uncompressed bytes; each slice becomes one independent zstd frame stream stored as one part file.
Because zstd output is never larger than input plus a few hundred bytes, every part stays below
1.9 GB when PART_SRC_BYTES is 1.8e9.

    python -m kb.cloud.pack --out <dir> [--kb-through YYYY-MM-DD] [--include PATH ...]

Default content (relative to the repo root, missing items are skipped, vec dirs only when complete):
    kb/state/kb.duckdb, kb/state/ledger.sqlite, kb/state/vec, kb/state/vec_v35,
    kb/state/p6, kb/state/p5, kb/state/p4c, kb/state/desk, kb/state/_library
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import zstandard

ROOT = Path(__file__).resolve().parents[2]
PART_SRC_BYTES = 1_800_000_000
IO_CHUNK = 16 * 1024 * 1024
ZSTD_LEVEL = 6
MANIFEST = "manifest.json"
DEFAULT_ITEMS = [
    "kb/state/kb.duckdb",
    "kb/state/ledger.sqlite",
    "kb/state/vec",
    "kb/state/vec_v35",
    "kb/state/p6",
    "kb/state/p5",
    "kb/state/p4c",
    "kb/state/desk",
    "kb/state/_library",  # per-doc library summaries: library_index + merge would drop them otherwise
]
VEC_REQUIRED = ("vec_fp16.npy", "vec_rows.parquet", "meta.json")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            b = fh.read(IO_CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _part_name(rel: str, idx: int) -> str:
    return f"{rel.replace('/', '__')}.part{idx:03d}.zst"


def _vec_complete(d: Path) -> bool:
    """Required files present and, when meta.json carries a `complete` flag, that flag is true.

    The retired vec/ index has no flag (treated as complete); vec_v35/ is only packed once W14 sets complete=true.
    """
    if not all((d / n).is_file() and (d / n).stat().st_size > 0 for n in VEC_REQUIRED):
        return False
    try:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return meta.get("complete", True) is not False


def collect_files(root: Path, items: list[str]) -> list[tuple[str, Path]]:
    """Expand items to (posix rel path, absolute path) pairs, skipping missing/incomplete ones."""
    out: list[tuple[str, Path]] = []
    for item in items:
        p = (root / item)
        if p.is_dir():
            if p.name.startswith("vec") and not _vec_complete(p):
                print(f"skip incomplete vec dir {item}", file=sys.stderr)
                continue
            for f in sorted(p.rglob("*")):
                if f.is_file() and not f.name.endswith((".tmp", "-wal", "-shm")):
                    out.append((f.relative_to(root).as_posix(), f))
        elif p.is_file():
            out.append((p.relative_to(root).as_posix(), p))
        else:
            print(f"skip missing {item}", file=sys.stderr)
    return out


def pack_file(rel: str, src: Path, out_dir: Path, part_src_bytes: int = PART_SRC_BYTES,
              level: int = ZSTD_LEVEL) -> dict:
    """Compress one file into parts; returns its manifest record (file entry + parts)."""
    cctx = zstandard.ZstdCompressor(level=level, threads=2)
    total_h = hashlib.sha256()
    parts: list[dict] = []
    total = 0
    with src.open("rb") as fh:
        idx = 0
        while True:
            name = _part_name(rel, idx)
            part_path = out_dir / name
            part_h = hashlib.sha256()
            src_bytes = 0
            with part_path.open("wb") as raw:
                with cctx.stream_writer(_HashingWriter(raw, part_h), closefd=False) as w:
                    while src_bytes < part_src_bytes:
                        b = fh.read(min(IO_CHUNK, part_src_bytes - src_bytes))
                        if not b:
                            break
                        total_h.update(b)
                        w.write(b)
                        src_bytes += len(b)
            if src_bytes == 0 and idx > 0:
                part_path.unlink()
                break
            parts.append({"file": rel, "part": idx, "name": name, "sha256": part_h.hexdigest(),
                          "bytes": part_path.stat().st_size, "src_bytes": src_bytes})
            total += src_bytes
            idx += 1
            if src_bytes < part_src_bytes:
                break
    return {"file": {"file": rel, "bytes": total, "sha256": total_h.hexdigest(), "parts": len(parts)},
            "parts": parts}


class _HashingWriter:
    """File-like wrapper that hashes everything written through it."""

    def __init__(self, raw, h):
        self._raw, self._h = raw, h

    def write(self, b):
        self._h.update(b)
        return self._raw.write(b)

    def flush(self):
        self._raw.flush()


def pack(root: Path, out_dir: Path, items: list[str] | None = None, kb_through: str | None = None,
         part_src_bytes: int = PART_SRC_BYTES) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    files, parts = [], []
    for rel, src in collect_files(root, items or DEFAULT_ITEMS):
        rec = pack_file(rel, src, out_dir, part_src_bytes)
        files.append(rec["file"])
        parts.extend(rec["parts"])
        print(f"packed {rel}: {rec['file']['bytes']} -> {sum(p['bytes'] for p in rec['parts'])} bytes "
              f"in {len(rec['parts'])} part(s)", flush=True)
    now = datetime.now(timezone.utc)
    manifest = {
        "version": 1,
        "created_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kb_through": kb_through or now.strftime("%Y-%m-%d"),
        "files": files,
        "parts": parts,
    }
    tmp = out_dir / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=1), encoding="utf-8", newline="\n")
    tmp.replace(out_dir / MANIFEST)
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="output directory for parts + manifest.json")
    ap.add_argument("--root", default=str(ROOT), help="repo root the item paths are relative to")
    ap.add_argument("--include", nargs="*", default=None, help="override the default item list")
    ap.add_argument("--kb-through", default=None, help="date the KB covers through (default: today UTC)")
    ap.add_argument("--part-src-bytes", type=int, default=PART_SRC_BYTES)
    a = ap.parse_args(argv)
    m = pack(Path(a.root), Path(a.out), a.include, a.kb_through, a.part_src_bytes)
    print(f"manifest: {len(m['files'])} files, {len(m['parts'])} parts, kb_through={m['kb_through']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
