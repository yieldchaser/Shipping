"""Freshness handling for Drewry AIS (irregular weekly) and for discontinued-upstream sources.

Drewry AIS was labelled "Discontinued" after Week 45 2026, but Drewry published Week 49 on 2026-12-08:
the source pauses (W44, W46-W48 skipped) and resumes. It is now "Weekly (irregular)" with a 21-day gap.
"""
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


def _drewry_ais():
    return next(x for x in gca.REGISTRY_DATA if x["category_id"] == "drewry_ais")


def test_drewry_ais_is_live_irregular_weekly():
    entry = _drewry_ais()
    assert not entry["frequency"].startswith("Discontinued")
    assert rf.ALLOWED_GAP[entry["frequency"]] == 21


def test_drewry_ais_pause_like_w45_to_w49_is_not_red(monkeypatch):
    # W45 issue 2026-11-12, next issue W49 2026-12-08: a 26-day pause must not fail the gate
    entry = _drewry_ais()
    facts = {"latest_raw_date": "2026-11-12", "latest_md_date": "2026-11-12",
             "latest_series_date": "", "backlog": 0}
    monkeypatch.setattr(ef, "TODAY", dt.date(2026, 12, 8))
    assert ef._fetch_state(entry, facts)["state"] == "GREEN"
    # a real stop still goes red: nothing for 43+ days
    monkeypatch.setattr(ef, "TODAY", dt.date(2026, 12, 26))
    assert ef._fetch_state(entry, facts)["state"] == "RED"


def test_drewry_ais_unparsed_raw_issue_is_parse_behind():
    entry = _drewry_ais()
    facts = {"latest_raw_date": "2026-12-08", "latest_md_date": "2026-11-12",
             "latest_series_date": "", "backlog": 1}
    status, _ = rf.status_for(entry, facts, dt.date(2026, 12, 8))
    assert status.startswith("PARSE BEHIND")


def test_discontinued_source_is_archived_and_green():
    entry = dict(_drewry_ais(), frequency="Discontinued (test)")
    facts = {"latest_raw_date": "2026-11-12", "latest_md_date": "2026-11-12",
             "latest_series_date": "", "backlog": 0}
    status, days = rf.status_for(entry, facts, dt.date(2026, 12, 7))
    assert status.startswith("ARCHIVED (Discontinued")
    assert days == 25
    assert ef._fetch_state(entry, facts)["state"] == "GREEN"
    assert ef._parsed_state(entry, facts, "2026-11-12")["state"] == "GREEN"
