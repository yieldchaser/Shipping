"""QA gate for the built Intelligence JSON (run after scripts.intel.build).

Run: python -m scripts.intel.qa_gate

Reads data/kb_site/ask_playbook.json (written by scripts/intel/build.py) and
checks, printing PASS/FAIL with a reason for each:

* 13 decision cards are present (cards = questions carrying an "action" field);
  they are the ask.DECISION_KEYS that resolved to a card, which is 10 timing
  segments + the dry_bulk / tanker / gas sectors. Container has no cycle phase,
  so it produces no decision card: 10 + 3 = 13.
* market_as_of is within 10 days of today (UTC).
* Every card's call is one of BUY / SELL / AVOID / HOLD.
* No NaN / Infinity tokens leaked into the JSON text (bare NaN/Infinity, which are
  illegal JSON; substring matches inside words are ignored).

Exit code 1 if any check fails.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys

from scripts.intel import ask
from scripts.intel.common import SITE

PLAYBOOK = SITE / "ask_playbook.json"
EXPECTED_DECISIONS = len(ask.TIMING) + len([s for s in ("dry_bulk", "tanker", "gas") if s in ask.SECTORS])
VALID_CALLS = {"BUY", "SELL / AVOID", "HOLD"}


def _check(name: str, ok: bool, reason: str) -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {reason}")
    return ok


def main() -> int:
    if not PLAYBOOK.exists():
        print(f"FAIL  build output: {PLAYBOOK} not found; run python -m scripts.intel.build first")
        return 1
    raw = PLAYBOOK.read_text(encoding="utf-8")
    data = json.loads(raw)
    cards = [c for c in (data.get("questions") or []) if "action" in c]
    ok = True

    # 1. decision cards
    n = len(cards)
    exp = EXPECTED_DECISIONS
    ok &= _check("decision cards", n == exp,
                 f"{n} present, expected {exp} (ask.TIMING {len(ask.TIMING)} + dry_bulk/tanker/gas sectors 3; container has no phase)")

    # 1b. narrative categories (when ask_narratives.json is present, Fleet & Supply and Cargo & Macro must not be empty)
    if (SITE / "ask_narratives.json").exists():
        by_cat = {}
        for q in (data.get("questions") or []):
            by_cat[q.get("category")] = by_cat.get(q.get("category"), 0) + 1
        empty_cats = [c for c in ("Fleet & Supply", "Cargo & Macro") if by_cat.get(c, 0) == 0]
        ok &= _check("narrative categories", not empty_cats,
                     f"Fleet & Supply={by_cat.get('Fleet & Supply', 0)}, Cargo & Macro={by_cat.get('Cargo & Macro', 0)}"
                     if not empty_cats else f"empty narrative categories: {empty_cats}")

    # 2. market_as_of freshness
    m = data.get("market_as_of")
    if m:
        try:
            asof = dt.date.fromisoformat(str(m)[:10])
            age = (dt.datetime.now(dt.timezone.utc).date() - asof).days
            # Weeks are labelled by their Friday (resample W-FRI), so mid-week data carries this
            # week's Friday: up to 6 days ahead is the current week, not a future date.
            ok &= _check("market_as_of", -6 <= age <= 10, f"{asof} is {age} days old (UTC today; current week's Friday to 10 days)")
        except ValueError:
            ok &= _check("market_as_of", False, f"unparseable value {m!r}")
    else:
        ok &= _check("market_as_of", False, "field missing")

    # 3. every card has a valid call
    bad = [(c.get("id"), c.get("action")) for c in cards if c.get("action") not in VALID_CALLS]
    ok &= _check("card calls", not bad and n > 0,
                 "all cards have BUY / SELL / AVOID / HOLD" if not bad and n else f"invalid or missing calls: {bad[:5]}")

    # 4. no bare NaN / Infinity tokens (illegal JSON; ignore substrings in words)
    bad_tokens = [t for t in ("NaN", "Infinity", "-Infinity") if re.search(rf"(?<![\w-]){re.escape(t)}\b", raw)]
    ok &= _check("no NaN/Infinity", not bad_tokens,
                 "clean JSON" if not bad_tokens else f"found {', '.join(bad_tokens)} in JSON text")

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
