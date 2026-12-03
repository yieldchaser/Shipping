#!/usr/bin/env python
"""CI assertion for the P8 dry-run gate (PLAN 13.1, gates.yaml P8).

Kept in kb/ rather than inline in the workflow so the same check runs on the laptop and on the
runner, and so `kb/tests/test_p8_update.py` can exercise it directly.

Usage: python kb/check_p8_gate.py [path/to/p8_dry.json]
Exits 0 when the dry-run report is a PASS, 1 otherwise (with the reasons printed).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent / "reports" / "p8_update.json"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    path = Path(argv[0]) if argv else DEFAULT
    try:
        rep = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        # Fail closed: an unreadable gate report is a failed gate, not a licence to proceed.
        print(f"P8 gate FAIL: cannot read {path}: {type(exc).__name__}: {exc}")
        return 1
    if not rep.get("pass"):
        reasons = rep.get("reasons") or ["report did not record a pass"]
        print("P8 gate FAIL: " + "; ".join(str(r) for r in reasons))
        return 1
    if rep.get("gate_key") != "weekly_dry_run_cost_usd_max":
        print(f"P8 gate FAIL: unexpected gate key {rep.get('gate_key')!r}")
        return 1
    print(f"P8 gate PASS: {rep.get('projected_cost_fmt')} <= "
          f"{rep.get('gate_value')} ({rep.get('gate_key')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
