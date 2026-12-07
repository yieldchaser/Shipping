"""Unpack a pack made by kb.cloud.pack, verifying every sha256.

    python -m kb.cloud.unpack --src <pack dir> [--root <repo root>] [--delete-parts]

Each part's sha256 is checked before it is decompressed; the reassembled file's sha256 is checked
before it replaces the destination (written to <dest>.unpack.tmp first, so a bad pack never clobbers
an existing file). Streaming only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import zstandard

from kb.cloud.pack import BUNDLE_SUFFIX, IO_CHUNK, MANIFEST, ROOT, _sha256_file


class PackError(RuntimeError):
    pass


def extract_bundle(tar_path: Path, dest_dir: Path) -> int:
    """Extract a pack bundle (flat tar of regular files) into dest_dir; rejects any member with a path."""
    import tarfile
    dest_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    with tarfile.open(tar_path, "r") as tf:
        for m in tf:
            name = m.name
            if not m.isfile() or "/" in name or "\\" in name or name in ("", ".", ".."):
                raise PackError(f"unsafe bundle member {name!r} in {tar_path.name}")
            src = tf.extractfile(m)
            tmp = dest_dir / (name + ".unpack.tmp")
            with tmp.open("wb") as out:
                while True:
                    b = src.read(IO_CHUNK)
                    if not b:
                        break
                    out.write(b)
            os.replace(tmp, dest_dir / name)
            n += 1
    return n


def verify_parts(src: Path, manifest: dict) -> None:
    for p in manifest["parts"]:
        f = src / p["name"]
        if not f.is_file():
            raise PackError(f"missing part {p['name']}")
        if f.stat().st_size != p["bytes"]:
            raise PackError(f"size mismatch {p['name']}: {f.stat().st_size} != {p['bytes']}")
        if _sha256_file(f) != p["sha256"]:
            raise PackError(f"sha256 mismatch {p['name']}")


def unpack(src: Path, root: Path, delete_parts: bool = False) -> dict:
    manifest = json.loads((src / MANIFEST).read_text(encoding="utf-8"))
    dctx = zstandard.ZstdDecompressor()
    parts_by_file: dict[str, list[dict]] = {}
    for p in manifest["parts"]:
        parts_by_file.setdefault(p["file"], []).append(p)
    for fe in manifest["files"]:
        rel = fe["file"]
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".unpack.tmp")
        h = hashlib.sha256()
        size = 0
        try:
            with tmp.open("wb") as out:
                for p in sorted(parts_by_file.get(rel, []), key=lambda x: x["part"]):
                    part_path = src / p["name"]
                    if not part_path.is_file():
                        raise PackError(f"missing part {p['name']}")
                    if _sha256_file(part_path) != p["sha256"]:
                        raise PackError(f"sha256 mismatch {p['name']}")
                    got = 0
                    with part_path.open("rb") as fh:
                        with dctx.stream_reader(fh) as r:
                            while True:
                                b = r.read(IO_CHUNK)
                                if not b:
                                    break
                                h.update(b)
                                out.write(b)
                                got += len(b)
                    if got != p["src_bytes"]:
                        raise PackError(f"decompressed size mismatch {p['name']}: {got} != {p['src_bytes']}")
                    size += got
            if size != fe["bytes"] or h.hexdigest() != fe["sha256"]:
                raise PackError(f"file sha256/size mismatch {rel}")
            os.replace(tmp, dest)
            if rel.endswith(BUNDLE_SUFFIX):
                n = extract_bundle(dest, root / rel[: -len(BUNDLE_SUFFIX)])
                dest.unlink()
                print(f"extracted {n} files from {rel}", flush=True)
        except BaseException:
            if tmp.exists():
                tmp.unlink()
            raise
        if delete_parts:
            for p in parts_by_file.get(rel, []):
                (src / p["name"]).unlink()
        print(f"unpacked {rel} ({size} bytes, sha256 ok)", flush=True)
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", required=True, help="directory holding the parts + manifest.json")
    ap.add_argument("--root", default=str(ROOT), help="repo root to restore files under")
    ap.add_argument("--delete-parts", action="store_true", help="delete each part once its file is verified (saves disk)")
    ap.add_argument("--verify-only", action="store_true", help="only verify part checksums")
    a = ap.parse_args(argv)
    src = Path(a.src)
    if a.verify_only:
        m = json.loads((src / MANIFEST).read_text(encoding="utf-8"))
        verify_parts(src, m)
        print(f"verified {len(m['parts'])} parts")
        return 0
    m = unpack(src, Path(a.root), a.delete_parts)
    print(f"unpacked {len(m['files'])} files, kb_through={m['kb_through']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
