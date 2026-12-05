"""Push/pull a KB pack to/from the PRIVATE Hugging Face dataset.

    python -m kb.cloud.hf_store push --pack-dir DIR [--dry-run] [--keep-prev N]
    python -m kb.cloud.hf_store pull --dest DIR [--revision TAG]
    python -m kb.cloud.hf_store tags

Environment:
    HF_TOKEN    access token (read for pull, write for push). Only ever read from the environment, never printed.
    KB_HF_REPO  dataset repo id (default yieldchaser/shipping-kb, private)

Layout in the dataset: current/<parts> + current/manifest.json. Before a push replaces current/, the existing
head commit is tagged `prev-<UTC stamp>`; after the push the new head is tagged `pack-<UTC stamp>`. A bad run is
rolled back by pulling with --revision <tag> and pushing that pack again (see docs/KB_CLOUD_WEEKLY.md).
The dataset is created private if it does not exist; an existing public repo is refused.
"""
from __future__ import annotations

import argparse
import json
import time
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from huggingface_hub import HfApi, snapshot_download
from huggingface_hub.utils import EntryNotFoundError, HfHubHTTPError, RepositoryNotFoundError

from kb.cloud.pack import MANIFEST

DEFAULT_REPO = "yieldchaser/shipping-kb"
PREFIX = "current"
KEEP_PREV = 3


def repo_id() -> str:
    return os.environ.get("KB_HF_REPO") or DEFAULT_REPO


def _api() -> HfApi:
    tok = os.environ.get("HF_TOKEN")
    if not tok:
        raise SystemExit("HF_TOKEN is not set in the environment")
    return HfApi(token=tok)


UPLOAD_ATTEMPTS = 4


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def plan(pack_dir: Path) -> list[tuple[str, int]]:
    """(repo path, bytes) for everything a push would upload."""
    m = json.loads((pack_dir / MANIFEST).read_text(encoding="utf-8"))
    names = [p["name"] for p in m["parts"]] + [MANIFEST]
    out = []
    for n in names:
        f = pack_dir / n
        if not f.is_file():
            raise SystemExit(f"pack incomplete: {n} missing in {pack_dir}")
        out.append((f"{PREFIX}/{n}", f.stat().st_size))
    return out


def _ensure_private(api: HfApi, rid: str) -> bool:
    """Returns True if the repo already existed. Refuses a public repo."""
    try:
        info = api.dataset_info(rid)
    except RepositoryNotFoundError:
        api.create_repo(rid, repo_type="dataset", private=True)
        return False
    if not info.private:
        raise SystemExit(f"{rid} is PUBLIC; refusing to push KB content")
    return True


def _has_current(api: HfApi, rid: str) -> bool:
    try:
        return any(f == f"{PREFIX}/{MANIFEST}" for f in api.list_repo_files(rid, repo_type="dataset"))
    except (RepositoryNotFoundError, EntryNotFoundError):
        return False


def push(pack_dir: Path, dry_run: bool = False, keep_prev: int = KEEP_PREV) -> dict:
    rid = repo_id()
    items = plan(pack_dir)
    total = sum(b for _, b in items)
    for path, b in items:
        print(f"{'would upload' if dry_run else 'upload'} {path} ({b} bytes)")
    print(f"{len(items)} files, {total} bytes -> dataset {rid} (private)")
    if dry_run:
        return {"dry_run": True, "files": len(items), "bytes": total}
    api = _api()
    existed = _ensure_private(api, rid)
    stamp = _stamp()
    prev_tag = None
    if existed and _has_current(api, rid):
        prev_tag = f"prev-{stamp}"
        api.create_tag(rid, tag=prev_tag, repo_type="dataset", tag_message="pack before replacement")
        print(f"tagged previous pack as {prev_tag}")
    m = json.loads((pack_dir / MANIFEST).read_text(encoding="utf-8"))
    # One commit for the whole pack keeps `current/` consistent, but a single Xet network error
    # aborts it (seen twice on the first 3.2 GB upload); already-uploaded chunks dedupe on retry.
    for attempt in range(1, UPLOAD_ATTEMPTS + 1):
        try:
            api.upload_folder(
                repo_id=rid, repo_type="dataset", folder_path=str(pack_dir), path_in_repo=PREFIX,
                allow_patterns=[n for n in [p["name"] for p in m["parts"]] + [MANIFEST]],
                delete_patterns=["*"],
                commit_message=f"KB pack kb_through={m.get('kb_through')} created={m.get('created_utc')}",
            )
            break
        except (ConnectionError, OSError) as e:
            if attempt == UPLOAD_ATTEMPTS:
                raise
            print(f"upload attempt {attempt} failed ({type(e).__name__}); retrying in 60s", flush=True)
            time.sleep(60)
    new_tag = f"pack-{stamp}"
    api.create_tag(rid, tag=new_tag, repo_type="dataset", tag_message=f"kb_through={m.get('kb_through')}")
    print(f"uploaded; tagged {new_tag}")
    _prune_prev(api, rid, keep_prev)
    return {"dry_run": False, "files": len(items), "bytes": total, "tag": new_tag, "prev_tag": prev_tag}


def _prune_prev(api: HfApi, rid: str, keep: int) -> None:
    refs = api.list_repo_refs(rid, repo_type="dataset")
    prev = sorted(t.name for t in refs.tags if t.name.startswith("prev-"))
    for old in prev[:-keep] if keep > 0 else prev:
        api.delete_tag(rid, tag=old, repo_type="dataset")
        print(f"pruned old tag {old}")


def pull(dest: Path, revision: str | None = None) -> Path:
    """Download current/* at `revision` (default main) into dest; returns the pack dir (dest/current)."""
    api = _api()
    dest.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=repo_id(), repo_type="dataset", revision=revision, token=api.token,
                      local_dir=str(dest), allow_patterns=[f"{PREFIX}/*"])
    pack_dir = dest / PREFIX
    if not (pack_dir / MANIFEST).is_file():
        raise SystemExit(f"no {PREFIX}/{MANIFEST} in {repo_id()}@{revision or 'main'}")
    return pack_dir


def tags() -> list[str]:
    api = _api()
    return sorted(t.name for t in api.list_repo_refs(repo_id(), repo_type="dataset").tags)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("push")
    p.add_argument("--pack-dir", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--keep-prev", type=int, default=KEEP_PREV)
    q = sub.add_parser("pull")
    q.add_argument("--dest", required=True)
    q.add_argument("--revision", default=None)
    sub.add_parser("tags")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "push":
            push(Path(a.pack_dir), a.dry_run, a.keep_prev)
        elif a.cmd == "pull":
            print(pull(Path(a.dest), a.revision))
        else:
            print("\n".join(tags()))
    except HfHubHTTPError as e:
        raise SystemExit(f"Hugging Face error: {e.__class__.__name__} status={getattr(e.response, 'status_code', '?')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
