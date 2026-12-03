"""Defect 54: the P7 discovery report copy would put a 101 MB blob in the tree and the P8 release.

`kb/p7_discovery.py --report` writes the *same* `json.dumps` payload to two places: the state
artefact (`kb/state/p7/discovery.json`, gitignored) and a report copy (`kb/reports/p7_discovery.json`).
That payload embeds every survivor row — 294,440 of them, 101,733,338 bytes measured 2026-12-03 — so
the report copy is a byte-for-byte duplicate of an already-ignored file.

Two things had to be true before the copy could be ignored, and both are asserted here rather than
assumed:

1. **No reader needs it.** If any consumer read `links` out of the report copy, ignoring the file
   would break the build silently. `kb/p7_report.check_discovery` — the only consumer — reads
   `counts`, `findings`, `questions`, `multihop_f1`, `fdr_max` and `oos_checked`, and the owner-facing
   C2 packet prints only the first four. This test pins that reading so a future edit cannot start
   depending on the 101 MB blob without failing here first.
2. **The ignore rule is real and narrow.** `git check-ignore` must match that exact path, and must
   NOT match the small owner-facing artefacts (`p7.json`, `p7.md`, `C2_EVAL.md`, `p7_eval.json`),
   which stay tracked deliberately — C2 exists to be read and reviewed.

The data lost by ignoring the copy is nil: the state artefact is written from the identical string,
and the `discovered_link` KB table holds the durable rows (`write_links`).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
KB = ROOT / "kb"
sys.path.insert(0, str(KB))

import p7_report as P  # noqa: E402

BULK_COPY = "kb/reports/p7_discovery.json"
# Small, owner-facing artefacts: the C2 packet and its inputs. These must stay reviewable in git.
TRACKED = ["kb/reports/p7.json", "kb/reports/p7.md", "kb/reports/C2_EVAL.md",
           "kb/reports/p7_eval.json"]


def _check_ignore(rel: str) -> bool:
    """`git check-ignore` exit 0 means the path is ignored; 1 means tracked; 128 means git failed."""
    r = subprocess.run(["git", "check-ignore", "-q", rel], cwd=str(ROOT),
                       capture_output=True, text=True)
    if r.returncode not in (0, 1):
        pytest.skip(f"git check-ignore unavailable here: {r.stderr.strip()}")
    return r.returncode == 0


def test_the_bulk_discovery_report_copy_is_git_ignored():
    """The 101 MB duplicate must not be committable — that is the whole fix."""
    assert _check_ignore(BULK_COPY), (
        f"{BULK_COPY} is not ignored; it would bloat the kb-build tree and the P8 release with a "
        "101 MB duplicate of kb/state/p7/discovery.json")


def test_the_owner_facing_artefacts_stay_tracked():
    """The fix must not swallow the packet the owner reads. Over-broad ignores are the failure mode."""
    for rel in TRACKED:
        assert not _check_ignore(rel), (
            f"{rel} became git-ignored; the C2 packet and its inputs must stay reviewable in git")


def test_no_consumer_reads_links_out_of_the_report_copy():
    """Pins the invariant the ignore rule rests on: `links` has no reader.

    `check_discovery` is the only consumer of the discovery artefact. It must be able to grade a
    report whose `links` key is absent entirely — which is exactly the situation a reader of the
    state artefact after any future slimming would face.
    """
    base = {"counts": {"findings": 30, "survivors": 35, "written": 35, "questions": 20,
                       "questions_graded": 20, "series": 9119, "tests": 100},
            "multihop_f1": 1.0, "fdr_max": 0.049834, "oos_checked": True,
            "findings": [{"kind": "lead_lag", "a": "commodity_iron_ore", "b": "freight_dry",
                          "stat": 0.4, "q": 0.01, "n": 30, "window_from": "2020-01-01",
                          "window_to": "2024-12-01", "evidence": ["series:a", "series:b"]}
                         for _ in range(30)],
            "questions": [{"id": f"Q-{i:02d}", "kind": "lead_lag", "hops": 3,
                           "question": f"question {i}"} for i in range(20)]}

    without = P.check_discovery(dict(base))
    assert without["present"] is True
    assert without["findings"] == 30 and without["questions"] == 20
    assert without["ok"] is True, without

    # Same verdict with the key present-but-empty, and with 294,440 rows: `links` must not move the
    # grade at all, because nothing reads it.
    assert P.check_discovery({**base, "links": []}) == without
    assert P.check_discovery({**base, "links": [{"kind": "x"} for _ in range(50)]}) == without


def test_the_report_copy_is_a_duplicate_not_the_only_record(tmp_path):
    """If the copy is ignored, the full record must still exist on disk somewhere durable."""
    state = ROOT / "kb" / "state" / "p7" / "discovery.json"
    if not state.exists():          # a fresh clone / CI checkout may not carry the state tree
        pytest.skip("state artefact not present in this checkout")
    import json
    d = json.loads(state.read_text(encoding="utf-8"))
    for key in ("links", "counts", "findings", "questions", "gates"):
        assert key in d, f"the durable state artefact lost `{key}`; the report copy is not a spare"
    assert len(d["links"]) > 0
    # And the state tree is ignored as well, so the bytes are local-only in both places by design.
    assert _check_ignore("kb/state/p7/discovery.json")
