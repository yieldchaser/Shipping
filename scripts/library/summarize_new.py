"""Write summaries for new Broker Library reports and deploy them to main.
Runbook (read it first): docs/RUNBOOK_SUMMARIZE_NEW_REPORTS.md

No API key and no Hugging Face access are needed: the AGENT running this (and its subagents)
reads each report and writes the summary. This tool picks the work, checks every answer hard,
writes the accepted ones into the Library and ships them. The weekly cloud job harvests them
from main into the KB cache, so they survive every later rebuild.

    python scripts/library/summarize_new.py status             # what is left; changes nothing
    python scripts/library/summarize_new.py export             # write work packets (one JSON per report)
    python scripts/library/summarize_new.py check              # validate answers, write nothing
    python scripts/library/summarize_new.py import             # validate + write accepted answers into the Library
    python scripts/library/summarize_new.py deploy             # commit Library files only, PR, merge, rebuild site
    python scripts/library/summarize_new.py api-run            # OPTIONAL: fill answers via an LLM API key instead

Work folder: .work/summaries/ (git-ignored): INSTRUCTIONS.md, packets/batch_NNN/<doc_id>.json,
answers/<doc_id>.json, rejects.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SHARDS = REPO / "data" / "kb_site" / "library"
PUB = REPO / "data" / "kb_site" / "library_pub"
WORK = REPO / ".work" / "summaries"
PACKETS, ANSWERS = WORK / "packets", WORK / "answers"
ALLOWED_PATHS = ("data/kb_site/library/", "data/kb_site/library_pub/")
MAX_CHARS = 24000            # text shown per report (same budget as the KB LLM pass)
SEGMENTS = {"Capesize", "Panamax", "Supramax", "Handysize", "VLCC", "Suezmax", "Aframax",
            "LNG", "LPG", "Container", "Other"}
DIRECTIONS = {"up", "down", "flat"}

INSTRUCTIONS = """# How to write one summary (read fully before starting)

You are a shipping-market analyst. For each packet file `packets/batch_NNN/<doc_id>.json`, read its
`text` (the report itself) and write ONE answer file `answers/<doc_id>.json`. Nothing else.

## Answer format (strict JSON, UTF-8)
{
  "doc_id": "<copy from packet>",
  "text_sha": "<copy from packet>",
  "summary": "2-5 sentences in English: what THIS report says (facts, moves, levels, views). Your own words.",
  "key_numbers": [{"value": "USD 148M", "quote": "exact text copied from the report containing that number"}],
  "market_calls": [{"segment": "VLCC", "direction": "up", "quote": "exact text copied from the report"}],
  "flag": "one short line on anything notable now (big move, policy, disruption) or null"
}
- `segment` is one of: Capesize Panamax Supramax Handysize VLCC Suezmax Aframax LNG LPG Container Other
- `direction` is one of: up down flat. Max 6 key_numbers and 6 market_calls (fewer is fine; [] if none).
- A filing or report with no narrative text at all (cover page only, exhibit index): answer
  {"doc_id": "...", "text_sha": "...", "skip": true, "reason": "cover page only"}.

## Rules the checker enforces (an answer that breaks one is rejected, with the reason)
1. Every `quote` must be copied character for character from `text` (a fragment of a sentence is fine).
2. Every number written in `summary` must appear in `text` (no arithmetic, no outside knowledge,
   no rounding: write "USD 148M" only if the text says 148M; spell small counts as the text does).
3. English only. 2-5 sentences, 120-1200 characters. Do not paste the report's sentences: summarise.
4. Use only what the report says. No opinions of your own, no facts from other reports or memory.
5. `doc_id` and `text_sha` copied exactly from the packet.
SEC filings: say what the company reports (results, fleet, deals, guidance, leadership changes).

When a batch is done, run `python scripts/library/summarize_new.py check` and fix every rejected answer.
"""


# ------------------------------------------------------------------ helpers
def sh(*args, check=True, capture=True) -> str:
    r = subprocess.run(list(args), cwd=REPO, check=check, capture_output=capture, text=True)
    return (r.stdout or "").strip()


def _norm(t: str) -> str:
    t = (t or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = t.replace("–", "-").replace("—", "-").replace(" ", " ").replace("\\$", "$")
    return re.sub(r"\s+", " ", t).strip()


def _cjk_share(t: str) -> float:
    t = t or ""
    return sum(1 for ch in t if "　" <= ch <= "鿿") / max(1, len(t))


def written(s) -> bool:
    """A written (LLM or agent) English summary, not the keyless 'key sentences' fallback."""
    return (isinstance(s, dict) and s.get("method", "llm") != "extractive" and bool(s.get("summary"))
            and _cjk_share(s["summary"]) <= 0.2)


def report_text(it: dict) -> str | None:
    p = REPO / (it.get("path") or "")
    if not it.get("path") or not p.is_file():
        return None
    t = p.read_text(encoding="utf-8", errors="replace")
    return re.sub(r"\A\s*---\n.*?\n---\s*\n", "", t, flags=re.S)       # drop YAML front matter


def text_sha(t: str) -> str:
    return hashlib.sha256(t.encode("utf-8")).hexdigest()[:16]


def truncate(t: str) -> str:
    if len(t) <= MAX_CHARS:
        return t
    head = t[:MAX_CHARS - 2000]
    return head + "\n\n[... report continues; summarise what is shown ...]\n\n" + t[-1500:]


def shard_files():
    return [f for f in sorted(SHARDS.glob("*.json")) if f.name not in ("index.json", "now.json")]


def issues() -> dict[str, dict]:
    out = {}
    for f in shard_files():
        for it in json.loads(f.read_text(encoding="utf-8")).get("issues", []):
            if it.get("doc_id") and it["doc_id"] not in out:
                out[it["doc_id"]] = it
    return out


def todo(no_sec: bool = False) -> list[dict]:
    res = [it for it in issues().values() if not written(it.get("summary"))
           and not (no_sec and (it.get("doc_type") or "").startswith("sec_"))]
    res.sort(key=lambda i: i.get("published_at") or "", reverse=True)
    return res


# ------------------------------------------------------------------ validation
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _nums(t: str) -> set[str]:
    out = set()
    for m in _NUM.findall(t or ""):
        v = m.replace(",", "").rstrip(".")
        out.add(v)
        if "." in v:
            out.add(v.rstrip("0").rstrip("."))
    return out


def validate(ans: dict, it: dict | None, text: str | None) -> list[str]:
    """Return a list of reasons; empty = accepted."""
    errs = []
    if it is None:
        return ["doc_id is not a Library issue"]
    if text is None:
        return ["report text file is missing; leave this one"]
    if ans.get("text_sha") != text_sha(text):
        errs.append("text_sha does not match the current report text (re-export and redo this one)")
    nt = _norm(text)
    if ans.get("skip"):
        prose = re.sub(r"[#|*_>\-\d\s.,:;()/$%]+", " ", text)
        if len(prose.split()) > 120:
            errs.append("skip refused: the report has narrative text, summarise it")
        if not (ans.get("reason") or "").strip():
            errs.append("skip needs a reason")
        return errs
    s = (ans.get("summary") or "").strip()
    if not isinstance(ans.get("summary"), str) or not s:
        return errs + ["summary missing"]
    if not 120 <= len(s) <= 1200:
        errs.append(f"summary is {len(s)} characters; must be 120-1200")
    sents = [x for x in re.split(r"(?<=[.!?])\s+", s) if x.strip()]
    if not 2 <= len(sents) <= 6:
        errs.append(f"summary has {len(sents)} sentences; must be 2-5")
    letters = [ch for ch in s if ch.isalpha()]
    if letters and sum(ch.isascii() for ch in letters) / len(letters) < 0.95:
        errs.append("summary must be in English")
    if s.lstrip().startswith(("#", "-", "*", "{")):
        errs.append("summary must be plain prose, no markdown or JSON")
    copied = [x for x in sents if len(x) >= 40 and _norm(x).rstrip(".") in nt]
    if len(copied) * 2 >= max(1, len(sents)):
        errs.append("summary copies the report's sentences; write it in your own words")
    allowed = _nums(text) | _nums(it.get("title") or "") | _nums(it.get("published_at") or "") \
        | {str(i) for i in range(0, 13)}
    bad_nums = sorted(n for n in _nums(s) if n not in allowed)
    if bad_nums:
        errs.append(f"numbers in summary not found in the report: {', '.join(bad_nums[:6])}")
    kn, mc = ans.get("key_numbers", []), ans.get("market_calls", [])
    if not isinstance(kn, list) or len(kn) > 6:
        errs.append("key_numbers must be a list of at most 6")
        kn = []
    if not isinstance(mc, list) or len(mc) > 6:
        errs.append("market_calls must be a list of at most 6")
        mc = []
    for i, k in enumerate(kn):
        q = _norm((k or {}).get("quote", "")) if isinstance(k, dict) else ""
        v = str((k or {}).get("value", "")) if isinstance(k, dict) else ""
        if not q or q not in nt:
            errs.append(f"key_numbers[{i}].quote is not copied exactly from the report")
        elif not v.strip() or not (_nums(v) & _nums(q)):
            errs.append(f"key_numbers[{i}].value must be a number that appears in its quote")
    for i, c in enumerate(mc):
        if not isinstance(c, dict):
            errs.append(f"market_calls[{i}] must be an object")
            continue
        if c.get("segment") not in SEGMENTS:
            errs.append(f"market_calls[{i}].segment must be one of {sorted(SEGMENTS)}")
        if c.get("direction") not in DIRECTIONS:
            errs.append(f"market_calls[{i}].direction must be up, down or flat")
        q = _norm(c.get("quote", ""))
        if not q or q not in nt:
            errs.append(f"market_calls[{i}].quote is not copied exactly from the report")
    fl = ans.get("flag")
    if fl is not None and (not isinstance(fl, str) or len(fl) > 240):
        errs.append("flag must be null or a short string")
    return errs


def to_summary(ans: dict) -> dict:
    return {"summary": ans["summary"].strip(),
            "key_numbers": [{"value": str(k["value"]), "quote": k["quote"].strip()} for k in ans.get("key_numbers") or []],
            "market_calls": [{"segment": c["segment"], "direction": c["direction"], "quote": c["quote"].strip()}
                             for c in ans.get("market_calls") or []],
            "flag": (ans.get("flag") or None), "method": "llm", "by": str(ans.get("model") or "agent")[:60],
            "written_at": time.strftime("%Y-%m-%d")}


def load_answers() -> dict[str, dict | str]:
    out = {}
    for f in sorted(ANSWERS.glob("*.json")) if ANSWERS.exists() else []:
        try:
            out[f.stem] = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:      # noqa: BLE001
            out[f.stem] = f"not valid JSON: {e}"
    return out


def judge(force: bool = False):
    iss = issues()
    acc, rej, skipped, already = {}, {}, [], []
    for did, ans in load_answers().items():
        if isinstance(ans, str):
            rej[did] = [ans]
            continue
        if ans.get("doc_id") != did:
            rej[did] = ["doc_id inside the file must equal the file name"]
            continue
        it = iss.get(did)
        if it is not None and written(it.get("summary")) and not force:
            already.append(did)
            continue
        errs = validate(ans, it, report_text(it) if it else None)
        if errs:
            rej[did] = errs
        elif ans.get("skip"):
            skipped.append(did)
        else:
            acc[did] = ans
    return acc, rej, skipped, already


# ------------------------------------------------------------------ commands
def cmd_status(a) -> int:
    iss = issues()
    left = todo()
    sec = sum(1 for i in left if (i.get("doc_type") or "").startswith("sec_"))
    print(f"Library issues: {len(iss)}; written summaries: {len(iss) - len(left)}; "
          f"still keyless/blank: {len(left)} ({len(left) - sec} broker, {sec} SEC)")
    for i in left[:12]:
        print(f"  {i.get('published_at')}  {i.get('publisher_id')}: {(i.get('title') or '')[:70]}")
    if ANSWERS.exists():
        print(f"answers waiting in {ANSWERS.relative_to(REPO)}: {len(list(ANSWERS.glob('*.json')))}")
    return 0


def cmd_export(a) -> int:
    items = todo(a.no_sec)
    if a.limit:
        items = items[: a.limit]
    if PACKETS.exists():
        shutil.rmtree(PACKETS)
    ANSWERS.mkdir(parents=True, exist_ok=True)
    done = {f.stem for f in ANSWERS.glob("*.json")}
    n = missing = 0
    for it in items:
        if it["doc_id"] in done:
            continue
        t = report_text(it)
        if t is None:
            missing += 1
            continue
        b = PACKETS / f"batch_{n // a.batch:03d}"
        b.mkdir(parents=True, exist_ok=True)
        (b / f"{it['doc_id']}.json").write_text(json.dumps({
            "doc_id": it["doc_id"], "text_sha": text_sha(t), "publisher": it.get("publisher_id"),
            "title": it.get("title"), "date": it.get("published_at"), "doc_type": it.get("doc_type"),
            "answer_file": f".work/summaries/answers/{it['doc_id']}.json", "text": truncate(t)},
            ensure_ascii=False, indent=1), encoding="utf-8")
        n += 1
    (WORK / "INSTRUCTIONS.md").write_text(INSTRUCTIONS, encoding="utf-8")
    nb = len(list(PACKETS.glob("batch_*"))) if PACKETS.exists() else 0
    print(f"exported {n} packets in {nb} batches of up to {a.batch} -> {PACKETS.relative_to(REPO)}"
          + (f"; {missing} skipped (no text file)" if missing else "")
          + (f"; {len(done)} already answered (kept)" if done else ""))
    print(f"each writer reads {(WORK / 'INSTRUCTIONS.md').relative_to(REPO)} and writes answers/<doc_id>.json")
    return 0


def cmd_check(a) -> int:
    acc, rej, skipped, already = judge(a.force)
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "rejects.json").write_text(json.dumps(rej, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"answers: {len(acc)} ok, {len(skipped)} skip (no narrative), {len(rej)} REJECTED, "
          f"{len(already)} already written (ignored)")
    for did, errs in list(rej.items())[:25]:
        print(f"  {did}: " + " | ".join(errs))
    if rej:
        print(f"all reasons: {(WORK / 'rejects.json').relative_to(REPO)}; fix those answer files and run check again")
    return 1 if rej else 0


def cmd_import(a) -> int:
    acc, rej, skipped, already = judge(a.force)
    if rej and not a.allow_rejects:
        cmd_check(a)
        print("import refused: fix the rejected answers first (or --allow-rejects to import only the good ones)")
        return 1
    changed = 0
    for f in shard_files():
        o = json.loads(f.read_text(encoding="utf-8"))
        dirty = False
        for it in o.get("issues", []):
            ans = acc.get(it.get("doc_id"))
            if ans:
                it["summary"] = to_summary(ans)
                dirty = True
                changed += 1
        if dirty:
            f.write_text(json.dumps(o, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="")
    print(f"imported {changed} summaries into {SHARDS.relative_to(REPO)} ({len(skipped)} skips, {len(rej)} rejected left out)")
    if changed:
        r = subprocess.run([sys.executable, "-c", "from scripts.intel import library; print(library.build()['totals'])"],
                           cwd=REPO, capture_output=True, text=True)
        if r.returncode:
            print(r.stderr[-2000:])
            return 1
        print("Library pages rebuilt:", r.stdout.strip().splitlines()[-1])
    return 0


def _only_summary_changed(path: str) -> str | None:
    """None if path differs from origin/main only in issues' summary fields, else the reason."""
    try:
        old = json.loads(sh("git", "show", f"origin/main:{path}"))
    except Exception:
        return "new file"
    new = json.loads((REPO / path).read_text(encoding="utf-8"))
    strip = lambda o: {**o, "issues": [{k: v for k, v in i.items() if k != "summary"} for i in o.get("issues", [])]}  # noqa: E731
    return None if strip(old) == strip(new) else "fields other than summary changed"


def cmd_deploy(a) -> int:
    sh("git", "fetch", "-q", "origin", "main")
    branch = sh("git", "rev-parse", "--abbrev-ref", "HEAD")
    if branch in ("main", "HEAD"):
        print("refused: work on a branch (git checkout -B summaries/<date> origin/main), not on main")
        return 1
    # -z: NUL-separated, unquoted paths; sh() strips the output, so never slice a fixed width
    raw = subprocess.run(["git", "status", "--porcelain", "-z", "--untracked-files=all"], cwd=REPO,
                         check=True, capture_output=True, text=True).stdout
    changed, recs = [], raw.split("\0")
    while recs:
        r = recs.pop(0)
        if len(r) > 3:
            changed.append(r[3:])
            if r[0] in "RC" and recs:
                changed.append(recs.pop(0))   # rename/copy: the source path follows
    changed = [p.replace("\\", "/") for p in changed]
    bad = [p for p in changed if not p.startswith(ALLOWED_PATHS) and not p.startswith(".work/")]
    if bad:
        print("refused: files outside the Library are modified; revert or commit them separately:\n  " + "\n  ".join(bad))
        return 1
    lib = [p for p in changed if p.startswith(ALLOWED_PATHS)]
    if not lib:
        print("nothing to deploy (run import first)")
        return 1
    for p in lib:
        if p.startswith("data/kb_site/library/"):
            why = _only_summary_changed(p)
            if why:
                print(f"refused: {p}: {why}. Only summaries may change; start again from origin/main.")
                return 1
    base = sh("git", "merge-base", "HEAD", "origin/main")
    if base != sh("git", "rev-parse", "origin/main"):
        moved = sh("git", "diff", "--name-only", base, "origin/main", "--", *ALLOWED_PATHS)
        if moved:
            print("refused: main changed the Library since this branch started. Redo on a fresh branch "
                  "(answers are kept): git checkout -B summaries/<date> origin/main && import && deploy")
            return 1
    if shutil.which("gh"):
        for st in ("in_progress", "queued"):
            busy = sh("gh", "run", "list", "--workflow", "kb_weekly_cloud.yml", "--status", st,
                      "--json", "databaseId", "-q", "length", check=False)
            if busy.strip() not in ("", "0"):
                print("refused: the weekly KB cloud job is running; it rewrites the Library shards. "
                      "Wait for it to finish, then redo on a fresh branch (answers are kept).")
                return 1
    n = sum(1 for _ in lib)
    sh("git", "add", "--", *ALLOWED_PATHS)
    sh("git", "commit", "-q", "-m", f"data(library): written summaries for new reports {time.strftime('%Y-%m-%d')}\n\n"
       f"Written by the agent per docs/RUNBOOK_SUMMARIZE_NEW_REPORTS.md; validated by scripts/library/summarize_new.py.")
    sh("git", "push", "-q", "-u", "origin", branch)
    if not shutil.which("gh"):
        print(f"pushed {branch}; gh CLI not found: open and merge the PR on GitHub, then run the intel_daily workflow")
        return 0
    url = sh("gh", "pr", "create", "--base", "main", "--head", branch, "--title",
             f"data(library): written summaries {time.strftime('%Y-%m-%d')}",
             "--body", f"{n} Library files updated (summary fields only). Validated by scripts/library/summarize_new.py.")
    print("PR:", url.splitlines()[-1])
    sh("gh", "pr", "merge", branch, "--squash")
    print("merged:", sh("gh", "pr", "view", branch, "--json", "state", "-q", ".state"))
    sh("gh", "workflow", "run", "intel_daily.yml", "-f", "skip_scoring=true", check=False)
    print("intel_daily dispatched: Library pages and counts go live in about 15 minutes. Verify (runbook).")
    return 0


# ------------------------------------------------------------------ optional: API writer
API_PROMPT = INSTRUCTIONS + "\n\nPACKET:\n{packet}\n\nReturn only the answer JSON object."


def _api_key() -> str | None:
    if os.environ.get("LIB_API_KEY"):
        return os.environ["LIB_API_KEY"]
    names = [f"AMD_TOKENLAB_API_KEY_{k.strip()}" for k in os.environ.get("LIB_KEYS", "").split(",") if k.strip()]
    if not names:
        return None
    import yaml
    cred = yaml.safe_load((Path.home() / ".dsh" / ".credentials.yaml").read_text(encoding="utf-8")) or {}
    keys = [(cred.get("refs") or {}).get(n) or cred.get(n) for n in names]
    keys = [k for k in keys if k]
    return keys[int(time.time()) % len(keys)] if keys else None


def cmd_api_run(a) -> int:
    import urllib.request
    base = os.environ.get("LIB_API_BASE", "https://api.tokenlab.amd.com/v1/chat/completions")
    model = os.environ.get("LIB_MODEL", "DeepSeek-V4-Flash")
    if not _api_key():
        print("no key: set LIB_API_KEY (+LIB_API_BASE, LIB_MODEL) or LIB_KEYS. Or write the answers yourself (export).")
        return 1
    ANSWERS.mkdir(parents=True, exist_ok=True)
    pk = sorted(PACKETS.glob("batch_*/*.json")) if PACKETS.exists() else []
    if not pk:
        print("no packets: run export first")
        return 1
    ok = 0
    for p in pk[: a.limit] if a.limit else pk:
        if (ANSWERS / p.name).exists():
            continue
        packet = json.loads(p.read_text(encoding="utf-8"))
        body = {"model": model, "temperature": 0.2, "max_tokens": 2000,
                "messages": [{"role": "user", "content": API_PROMPT.format(packet=json.dumps(packet, ensure_ascii=False))}]}
        req = urllib.request.Request(base, data=json.dumps(body).encode(), headers={
            "Authorization": f"Bearer {_api_key()}", "Content-Type": "application/json", "User-Agent": "shipping-kb/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                txt = json.loads(r.read())["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", txt, re.S)
            ans = json.loads(m.group(0)) if m else {}
            ans.setdefault("doc_id", packet["doc_id"]); ans.setdefault("text_sha", packet["text_sha"])
            ans["model"] = model
            (ANSWERS / p.name).write_text(json.dumps(ans, ensure_ascii=False, indent=1), encoding="utf-8")
            ok += 1
        except Exception as e:      # noqa: BLE001
            print(f"  {p.stem}: {e}")
    print(f"api-run wrote {ok} answers; now run check")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["status", "export", "check", "import", "deploy", "api-run"])
    ap.add_argument("--no-sec", action="store_true", help="broker reports only")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--batch", type=int, default=20, help="packets per batch folder (one batch per subagent)")
    ap.add_argument("--force", action="store_true", help="allow replacing an existing written summary")
    ap.add_argument("--allow-rejects", action="store_true", help="import the good answers even if some are rejected")
    a = ap.parse_args(argv)
    return {"status": cmd_status, "export": cmd_export, "check": cmd_check, "import": cmd_import,
            "deploy": cmd_deploy, "api-run": cmd_api_run}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
