"""Summarise new Broker Library reports with an LLM and deploy them. Runbook: docs/RUNBOOK_SUMMARIZE_NEW_REPORTS.md

Runs from a plain checkout of main. The weekly cloud job gives every new report a keyless
"key sentences" summary; this script replaces those (and any blank or non-English ones) with
written LLM summaries, and makes sure the weekly job keeps them.

    python scripts/library/summarize_new.py status            # what is left, nothing changed
    python scripts/library/summarize_new.py run --dry-run     # list the reports it would summarise
    python scripts/library/summarize_new.py run               # summarise, update pages, push cache to HF
    python scripts/library/summarize_new.py run --no-sec      # broker reports only (skip SEC filings)

Steps of `run`:
  1. Overlay the KB code (kb/) from origin/kb-build into a temp dir, exactly as CI does.
  2. Pull the summary cache (one bundle) from the Hugging Face dataset into LIB_CACHE.
  3. Every Library issue (data/kb_site/library/*.json) whose cache entry is missing, blank,
     not in English, or keyless ("extractive") is summarised from its report text
     (the issue's `path`, a markdown file in this repo). Quotes are kept only if verbatim.
  4. Summaries are attached to the shards, the Library pages are rebuilt
     (scripts.intel.library), and the cache bundle is pushed back to Hugging Face so the
     weekly cloud merge keeps them.
  Then commit data/kb_site/library* and open a PR (runbook step 3).

Model access (OpenAI-compatible chat API), first match wins:
  LIB_API_KEY (+ LIB_API_BASE, LIB_MODEL)   any provider, e.g. LIB_API_BASE=https://api.openai.com/v1/chat/completions
  LIB_KEYS=12,13                            AMD Token Lab keys AMD_TOKENLAB_API_KEY_12.. from ~/.dsh/.credentials.yaml
Default model: DeepSeek-V4-Flash on AMD Token Lab. Hugging Face: HF_TOKEN env or a cached `hf auth login`.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SHARDS = REPO / "data" / "kb_site" / "library"
CACHE = Path(os.environ.get("LIB_CACHE", Path.home() / ".shipping_kb" / "library_summaries"))
BUNDLE_REL = "kb/state/_library/summaries"     # the HF file is BUNDLE_REL + ".bundle.tar"
SEC_PREFIX = "sec_"


# ----------------------------------------------------------------- kb code overlay
def overlay_kb() -> Path:
    """git archive origin/kb-build kb -> temp dir on sys.path (same as the CI overlay)."""
    subprocess.run(["git", "-C", str(REPO), "fetch", "-q", "origin", "kb-build"], check=True)
    tmp = Path(tempfile.mkdtemp(prefix="kbcode_"))
    arc = subprocess.run(["git", "-C", str(REPO), "archive", "origin/kb-build", "kb"],
                         check=True, capture_output=True).stdout
    tar_path = tmp / "kb.tar"
    tar_path.write_bytes(arc)
    with tarfile.open(tar_path) as t:
        t.extractall(tmp)
    tar_path.unlink()
    sys.path.insert(0, str(tmp))
    return tmp


def setup_llm():
    import kb.library_llm as L
    if os.environ.get("LIB_API_KEY"):
        key = os.environ["LIB_API_KEY"]
        L._key = lambda: key            # noqa: E731  any OpenAI-compatible provider
        if os.environ.get("LIB_API_BASE"):
            L.BASE = os.environ["LIB_API_BASE"]
    return L


# ----------------------------------------------------------------- HF cache sync
def _hf():
    from huggingface_hub import HfApi
    from kb.cloud.hf_store import PREFIX, repo_id
    return HfApi(token=os.environ.get("HF_TOKEN") or None), repo_id(), PREFIX


def pull_cache() -> int:
    """Download the summaries bundle from HF and add its entries to CACHE (local newer LLM entries win)."""
    import zstandard
    from huggingface_hub import hf_hub_download
    from kb.cloud.pack import MANIFEST
    api, rid, pre = _hf()
    m = json.load(open(hf_hub_download(rid, f"{pre}/{MANIFEST}", repo_type="dataset",
                                       token=api.token, force_download=True), encoding="utf-8"))
    parts = sorted([p for p in m["parts"] if p["file"] == BUNDLE_REL + ".bundle.tar"], key=lambda p: p["part"])
    if not parts:
        print("HF: no summaries bundle yet")
        return 0
    tmp = Path(tempfile.mkdtemp(prefix="sumbundle_"))
    tar_path = tmp / "summaries.tar"
    dctx = zstandard.ZstdDecompressor()
    with tar_path.open("wb") as out:
        for p in parts:
            src = hf_hub_download(rid, f"{pre}/{p['name']}", repo_type="dataset", token=api.token)
            with open(src, "rb") as fh:
                dctx.copy_stream(fh, out)
    CACHE.mkdir(parents=True, exist_ok=True)
    added = 0
    with tarfile.open(tar_path) as t:
        for mem in t.getmembers():
            name = Path(mem.name).name
            if not mem.isfile() or not name.endswith(".json"):
                continue
            dst = CACHE / name
            data = t.extractfile(mem).read()
            if dst.exists() and _is_llm(json.loads(dst.read_text(encoding="utf-8"))) \
                    and not _is_llm(json.loads(data.decode("utf-8"))):
                continue                    # keep a local written summary over a cloud keyless one
            dst.write_bytes(data)
            added += 1
    print(f"HF: {added} cache entries pulled into {CACHE}")
    return added


def push_cache() -> None:
    """Bundle CACHE into one tar and replace the summaries bundle on HF (manifest updated)."""
    from huggingface_hub import CommitOperationAdd, CommitOperationDelete, hf_hub_download
    from kb.cloud.pack import MANIFEST, make_bundle, pack_file
    api, rid, pre = _hf()
    m = json.load(open(hf_hub_download(rid, f"{pre}/{MANIFEST}", repo_type="dataset",
                                       token=api.token, force_download=True), encoding="utf-8"))
    out = Path(tempfile.mkdtemp(prefix="sumpush_"))
    tar_path, n_files = make_bundle(CACHE.parent, CACHE.name, out / "_tmp")   # same format as the CI pack
    files = range(n_files)
    rel = BUNDLE_REL + ".bundle.tar"
    old = [p["name"] for p in m["parts"] if p["file"] == rel or p["file"].startswith(BUNDLE_REL + "/")]
    m["files"] = [x for x in m["files"] if not (x["file"] == rel or x["file"].startswith(BUNDLE_REL + "/"))]
    m["parts"] = [p for p in m["parts"] if not (p["file"] == rel or p["file"].startswith(BUNDLE_REL + "/"))]
    rec = pack_file(rel, tar_path, out)
    m["files"].append(rec["file"])
    m["parts"] += rec["parts"]
    (out / MANIFEST).write_text(json.dumps(m, indent=1), encoding="utf-8", newline="\n")
    new = [p["name"] for p in rec["parts"]]
    ops = [CommitOperationAdd(f"{pre}/{n}", str(out / n)) for n in new + [MANIFEST]]
    ops += [CommitOperationDelete(f"{pre}/{n}") for n in old if n not in new]
    api.create_commit(rid, operations=ops, repo_type="dataset",
                      commit_message=f"library summaries: {len(files)} cached ({time.strftime('%Y-%m-%d')})")
    print(f"HF: pushed summaries bundle ({len(files)} entries)")


# ----------------------------------------------------------------- what needs doing
def _cjk_share(t: str) -> float:
    t = t or ""
    return sum(1 for ch in t if "　" <= ch <= "鿿") / max(1, len(t))


def _is_llm(d: dict) -> bool:
    sm = d.get("summary") or {}
    return (d.get("method", "llm") == "llm" and bool(sm.get("summary"))
            and _cjk_share(sm.get("summary")) <= 0.2)


def issues() -> list[dict]:
    out, seen = [], set()
    for f in sorted(SHARDS.glob("*.json")):
        if f.name in ("index.json", "now.json"):
            continue
        for it in json.loads(f.read_text(encoding="utf-8")).get("issues", []):
            if it.get("doc_id") and it["doc_id"] not in seen:
                seen.add(it["doc_id"])
                out.append(it)
    return out


def todo(no_sec: bool) -> list[dict]:
    res = []
    for it in issues():
        if no_sec and (it.get("doc_type") or "").startswith(SEC_PREFIX):
            continue
        p = CACHE / f"{it['doc_id']}.json"
        if p.exists():
            try:
                if _is_llm(json.loads(p.read_text(encoding="utf-8"))):
                    continue
            except Exception:
                pass
        res.append(it)
    res.sort(key=lambda i: i.get("published_at") or "", reverse=True)
    return res


# ----------------------------------------------------------------- summarise
def summarise(items: list[dict], workers: int) -> tuple[int, int]:
    L = setup_llm()
    import kb.library_summarize as S
    model = os.environ.get("LIB_MODEL", S.MODEL)

    def one(it):
        path = REPO / (it.get("path") or "")
        if not path.is_file():
            return it, None, "no text file"
        text = path.read_text(encoding="utf-8", errors="replace")
        res = L.summarize_text(model, S.smart_truncate(text), it.get("title") or "",
                               it.get("publisher_id") or "", str(it.get("published_at") or ""))
        clean = S._validate_summary(res, text)
        if not clean["summary"]:
            return it, None, "blank or non-English reply"
        return it, (L.content_hash(text), clean), None

    ok = bad = 0
    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        for n, fut in enumerate(cf.as_completed([ex.submit(one, it) for it in items]), 1):
            try:
                it, got, why = fut.result()
            except Exception as e:      # noqa: BLE001  one bad call must not stop the pass
                bad += 1
                print(f"  error: {e}")
                continue
            if got is None:
                bad += 1
                print(f"  skip {it['doc_id']} {it.get('title', '')[:50]}: {why}")
                continue
            h, clean = got
            (CACHE / f"{it['doc_id']}.json").write_text(json.dumps(
                {"doc_id": it["doc_id"], "text_hash": h, "summary": dict(clean, method="llm"), "method": "llm",
                 "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, ensure_ascii=False),
                encoding="utf-8")
            ok += 1
            if n % 20 == 0:
                print(f"  {n}/{len(items)} done, {ok} ok, spend ${L.points_spent():.3f}, "
                      f"key budget left {L.remaining_budget()}, {time.time() - t0:.0f}s")
            if not L.budget_safe():
                print("  key budget low: stopping (rerun with another key; finished work is kept)")
                break
    print(f"summarised {ok}, failed/skipped {bad}, spend ${L.points_spent():.3f}")
    return ok, bad


def attach() -> int:
    """Put every cached summary on its issue in data/kb_site/library/*.json."""
    changed = 0
    for f in sorted(SHARDS.glob("*.json")):
        if f.name in ("index.json", "now.json"):
            continue
        o = json.loads(f.read_text(encoding="utf-8"))
        dirty = False
        for it in o.get("issues", []):
            p = CACHE / f"{it.get('doc_id')}.json"
            if p.exists():
                s = json.loads(p.read_text(encoding="utf-8")).get("summary")
                if s and s != it.get("summary"):
                    it["summary"] = s
                    dirty = True
                    changed += 1
        if dirty:
            f.write_text(json.dumps(o, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="")
    print(f"attached {changed} new or changed summaries to the Library shards")
    return changed


def status() -> int:
    items = issues()
    left = todo(no_sec=False)
    sec = sum(1 for i in left if (i.get("doc_type") or "").startswith(SEC_PREFIX))
    print(f"Library issues: {len(items)}; without a written LLM summary: {len(left)} "
          f"({len(left) - sec} broker, {sec} SEC). Local cache: {CACHE}")
    for i in left[:15]:
        print(f"  {i.get('published_at')}  {i.get('publisher_id')}: {i.get('title', '')[:70]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["status", "run"])
    ap.add_argument("--no-sec", action="store_true", help="broker reports only")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=int(os.environ.get("LIB_CONC", "4")))
    ap.add_argument("--dry-run", action="store_true", help="list what would be summarised; change nothing")
    ap.add_argument("--no-pull", action="store_true", help="skip pulling the cache from HF")
    ap.add_argument("--no-push", action="store_true", help="skip pushing the cache to HF")
    a = ap.parse_args(argv)
    overlay_kb()
    if not a.no_pull:
        pull_cache()
    if a.cmd == "status":
        return status()
    items = todo(a.no_sec)[: a.limit] if a.limit else todo(a.no_sec)
    print(f"to summarise: {len(items)}")
    if a.dry_run:
        for i in items[:40]:
            print(f"  {i.get('published_at')}  {i.get('publisher_id')}: {i.get('title', '')[:70]}")
        return 0
    if items:
        summarise(items, a.workers)
    if attach():
        subprocess.run([sys.executable, "-c", "from scripts.intel import library; print(library.build()['totals'])"],
                       cwd=REPO, check=True)
    if not a.no_push:
        push_cache()
    print("next: commit data/kb_site/library data/kb_site/library_pub and open a PR (runbook step 3)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
