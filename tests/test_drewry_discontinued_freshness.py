"""Unit tests for discontinued-upstream handling in registry_facts and e2e_freshness."""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "audit"))
sys.path.insert(0, str(ROOT / "scripts" / "verify"))

import e2e_freshness as ef  # noqa: E402
import generate_cadence_audit as gca  # noqa: E402
import registry_facts as rf  # noqa: E402


def test_drewry_ais_marked_discontinued_and_green_when_parsed():
    entry = next(x for x in gca.REGISTRY_DATA if x["category_id"] == "drewry_ais")
    assert entry["frequency"].startswith("Discontinued")

    facts = {
        "latest_raw_date": "2026-11-12",
        "latest_md_date": "2026-11-12",
        "latest_series_date": "",
        "backlog": 0,
    }
    status, days = rf.status_for(entry, facts, dt.date(2026, 12, 7))
    assert status.startswith("ARCHIVED (Discontinued")
    assert days == 25

    fetched = ef._fetch_state(entry, facts)
    parsed = ef._parsed_state(entry, facts, "2026-11-12")
    assert fetched["state"] == "GREEN"
    assert parsed["state"] == "GREEN"
    assert "2026-11-12" in fetched["detail"]


def test_discontinued_source_still_flags_unparsed_raw_issue():
    entry = next(x for x in gca.REGISTRY_DATA if x["category_id"] == "drewry_ais")
    facts = {
        "latest_raw_date": "2026-12-07",
        "latest_md_date": "2026-11-12",
        "latest_series_date": "",
        "backlog": 1,
    }
    parsed = ef._parsed_state(entry, facts, "2026-11-12")
    assert parsed["state"] == "RED"
    assert "lags raw" in parsed["detail"]
