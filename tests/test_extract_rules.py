"""W16 rule extraction tests: real short snippets from broker reports (no book text)."""
from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

import pytest

KB = Path(__file__).resolve().parents[1] / "kb"
sys.path.insert(0, str(KB))

from extract_rules import extract_doc, spec_for  # noqa: E402
from extract_rules import engine as E  # noqa: E402

AGORA = ("| Item | Actual last | % weekly | % 4-weekly |\n| EUR / USD | 1,1482 | -1,10% | -1,70% |\n"
         "| USD / INR | 94,935 | -0,53% | -0,81% |\n| USD / TRY | 48,675 | 0,37% | 1,51% |")
INTERMODAL = ("| Capesize | 180K 1yr TC | 43,500 | 43,750 | -0.6% | -250 | 25,238 | 27,014 |\n"
              "| Panamax | 76K 1yr TC | 19,500 | 19,500 | 0.0% | 0 | 13,226 | 15,024 |")
INTERMODAL_HDR = "| $/day | 09/10/2026 | 02/10/2026 | % | Diff | 2025 | 2024 |\n" + INTERMODAL.replace("180K 1yr TC | ", "").replace("76K 1yr TC | ", "")
VV = ("| Age | Tankers / VLCC | Bulkers / Cape | Containers / Post Pmax |\n"
      "| 0 | +0.2% (320k) | +2.1% (180k) | -0.4% (7000) |\n| 5 | +0.2% (320k) | +1.0% (180k) | -0.3% (7000) |")
STAR = "| BCI | BPI |\n| 5,784 | 2,407 |\n| WoW: +0.28% | WoW: +6.93% |\n| YoY: +59.47% | YoY: +31.39% |"
GIBSON = ("|  | wk on wk change | Oct 22nd | Oct 15th |\n| Rotterdam VLSFO | +14 | 747 | 733 |\n"
          "| Rotterdam LSMGO | +26 | 1401 | 1,375 |")
DREWRY_BULLETS = ("\n- one line per year 2024-2026; latest 2026 week 43: 9.008 (mdwt)\n"
                  "- **per tonne price of bunker at the end of the week:** $933\n")
WCI = "| Route / Index | Assessed Value |\n| World Container Index (Composite) | $4,389 |\n| Shanghai - Rotterdam | $3,615 |\n| Rotterdam - Shanghai | N/A |"
PROSE_RATES = ("Rates have firmed around WS 15 points from last week and heading to the end August/early "
               "September fixing window we may still see some more firming.")
PROSE_SALE = ("On March 5th, the 12 year-old AHTS vessel Bourbon Liberty 309 was sold to an undisclosed buyer "
              "for USD 10.82 million.")
PROSE_SANCTION = ("On June 22, the US Treasury Department issued Iran General License X, authorizing the "
                  "production, sale, delivery, and offloading of Iranian-origin crude through August 21, 2026.")


def _doc(pub: str, date: str = "2026-10-13", dtype: str = "broker_weekly") -> dict:
    return {"doc_id": "d1", "publisher_id": pub, "doc_type": dtype, "published_at": dt.date.fromisoformat(date)}


def _table(body: str, heading: str = "Report") -> dict:
    return {"chunk_id": "c_t", "ord": 0, "kind": "table", "body": body, "heading_path": [heading], "sentences": []}


def _prose(body: str, cid: str = "c_p") -> dict:
    sents, start = [], 0
    for m in list(re.finditer(r"(?<=[.!?])\s+(?=[A-Z])", body)) + [None]:
        end = m.start() if m else len(body)
        if body[start:end].strip():
            sents.append((len(sents), start, end))
        start = m.end() if m else end
    return {"chunk_id": cid, "ord": 1, "kind": "prose", "body": body, "heading_path": [], "sentences": sents, "extract": True}


class FakeLinker:
    def __init__(self, mapping):
        self.mapping = mapping

    def tag(self, text):
        return [eid for name, eid in self.mapping.items() if name.lower() in text.lower()]


def _vals(out):
    return {(o["measurement"], o["row_label"]): (o["value"], o["raw_cell"]) for o in out["observations"]}


# ------------------------------------------------------------------ numbers and dates
def test_parse_number_conventions():
    assert E.parse_number("2,917")["value"] == 2917.0
    assert E.parse_number("$35,860")["unit"] == "usd"
    assert E.parse_number("-15.1%")["value"] == -15.1
    assert E.parse_number("1,1640", "eu")["value"] == 1.164
    assert E.parse_number("3.037", "eu")["value"] == 3037.0
    assert E.parse_number("0,20%", "eu")["value"] == 0.2
    assert E.parse_number("1,1640", "us") is None          # not a valid US number: never guessed
    assert E.parse_number("N/A") is None and E.parse_number("180K 1yr TC") is None


def test_parse_number_wrapped_cells_keep_only_the_printed_token():
    p = E.parse_number("+0.2% (320k)")
    assert p["printed"] == "+0.2%" and p["value"] == 0.2
    assert E.parse_number("WoW: +0.28%")["printed"] == "+0.28%"


def test_parse_date_formats():
    ref = dt.date(2026, 10, 13)
    assert E.parse_date("09/10/2026", ref, True)[0] == dt.date(2026, 10, 9)
    assert E.parse_date("09/10/2026", ref, False)[0] == dt.date(2026, 9, 10)
    assert E.parse_date("Oct 22nd", ref)[0] == dt.date(2026, 10, 22)
    assert E.parse_date("2-Oct", ref)[0] == dt.date(2026, 10, 2)
    assert E.parse_date("Oct-26", ref) == (dt.date(2026, 10, 1), dt.date(2026, 10, 31))
    assert E.parse_date("$/day", ref) is None


# ------------------------------------------------------------------ tables per publisher
def test_agora_eu_convention_from_header_line():
    chunks = [{"chunk_id": "c0", "ord": 0, "kind": "prose", "extract": False, "sentences": [],
               "body": "number convention: **EU** (comma is the decimal point)"}, _table(AGORA)]
    out = extract_doc(_doc("Agora Shipbroking Corporation"), chunks)
    v = _vals(out)
    assert v[("Actual last", "EUR / USD")] == (1.1482, "1,1482")
    assert v[("% weekly", "USD / INR")] == (-0.53, "-0,53%")
    assert out["extractor"] == "rules:agora@1.0"


def test_intermodal_header_dates_drive_period():
    out = extract_doc(_doc("Intermodal Shipbrokers"), [_table(INTERMODAL_HDR)])
    cap = [o for o in out["observations"] if o["row_label"].startswith("Capesize") and o["value"] == 43750.0]
    assert cap and cap[0]["period_from"] == dt.date(2026, 10, 2)
    assert any(o["raw_cell"] == "-0.6%" and o["unit"] == "pct" for o in out["observations"])


def test_vesselsvalue_parenthetical_numbers():
    out = extract_doc(_doc("VesselsValue (via Hellenic Shipping News)"), [_table(VV)])
    raws = {o["raw_cell"] for o in out["observations"]}
    assert {"+0.2%", "+2.1%", "-0.4%", "7000"} <= raws


def test_star_asia_prefixed_cells():
    out = extract_doc(_doc("Star Asia Shipbroking"), [_table(STAR)])
    assert {"+0.28%", "+6.93%", "+59.47%", "5,784"} <= {o["raw_cell"] for o in out["observations"]}


def test_gibson_ordinal_date_columns():
    out = extract_doc(_doc("Gibson Shipbrokers", "2026-10-22"), [_table(GIBSON)])
    o = [x for x in out["observations"] if x["raw_cell"] == "733"][0]
    assert o["period_from"] == dt.date(2026, 10, 15)
    assert any(x["raw_cell"] == "1,375" and x["value"] == 1375.0 for x in out["observations"])


def test_drewry_bullets_and_wci_table():
    out = extract_doc(_doc("Drewry Maritime Research"), [
        {"chunk_id": "c_k", "ord": 0, "kind": "prose", "body": DREWRY_BULLETS, "sentences": [], "extract": False},
        _table(WCI)])
    raws = {o["raw_cell"] for o in out["observations"]}
    assert {"9.008", "$933", "$4,389", "$3,615"} <= raws
    assert "N/A" not in raws


def test_generic_fallback_for_unknown_publisher():
    out = extract_doc(_doc("Some New Broker Ltd"), [_table(INTERMODAL_HDR)])
    assert out["extractor"] == "rules:generic@1.0" and out["observations"]
    assert all(o["method"] == "rules:generic@1.0" for o in out["observations"])


def test_dispatch_by_publisher_and_doc_type():
    assert spec_for("Intermodal Shipbrokers").name == "intermodal"
    assert spec_for("SSY (Simpson Spence Young)").name == "ssy"
    assert spec_for("Vale S.A.", "sec_6k").name == "sec_issuers"
    assert spec_for(None).name == "generic"


# ------------------------------------------------------------------ prose rows
def test_market_move_claim_and_event_from_sentence():
    out = extract_doc(_doc("Gibson Shipbrokers"), [_prose(PROSE_RATES)], FakeLinker({"rates": "index:x"}))
    kept = out["gated"][0]["kept"]
    assert kept["claims"] and kept["claims"][0]["direction"] == "up"
    assert kept["claims"][0]["kind"] == "forecast"
    ev = kept["events"][0]
    assert ev["type"] == "market_move" and ev["magnitude_printed"] == "15 points"
    assert all(r["extractor"] == "rules:gibson@1.0" for rs in kept.values() for r in rs)


def test_event_type_and_printed_when():
    out = extract_doc(_doc("Gibson Shipbrokers"), [_prose(PROSE_SANCTION)], FakeLinker({}))
    ev = out["gated"][0]["kept"]["events"][0]
    assert ev["type"] == "sanction_policy"
    assert ev["when_printed"] in PROSE_SANCTION


def test_sold_to_edge_with_printed_price():
    link = FakeLinker({"Bourbon Liberty 309": "vessel:imo:9000001"})
    link.tag = lambda text, m=link.mapping: ["vessel:imo:9000001"] if "Bourbon Liberty 309" in text else []
    out = extract_doc(_doc("Banchero Costa"), [_prose(PROSE_SALE)], link)
    edges = out["gated"][0]["kept"]["state_facts"]
    assert edges and edges[0]["type"] == "SOLD_TO" and edges[0]["src"] == "vessel:imo:9000001"
    assert edges[0]["attrs_printed"] == [{"key": "price", "value_as_printed": "USD 10.82 million"}]
    assert "company:new:" in edges[0]["dst"]
    assert out["gated"][0]["new_entities"]


# ------------------------------------------------------------------ anti-fabrication
def test_every_observation_is_verbatim_in_source():
    for body, pub in ((AGORA, "Agora Shipbroking Corporation"), (VV, "VesselsValue"), (STAR, "Star Asia")):
        out = extract_doc(_doc(pub), [_table(body)])
        for o in out["observations"]:
            assert o["raw_cell"] in body
            assert E.parse_number(o["raw_cell"], o["conv"])["value"] == o["value"]


def test_verify_observation_rejects_altered_value_and_foreign_cell():
    good = {"raw_cell": "1,375", "value": 1375.0, "conv": "us"}
    E.verify_observation(good, "| 1,375 |")
    with pytest.raises(E.FabricationError):
        E.verify_observation({**good, "value": 1376.0}, "| 1,375 |")
    with pytest.raises(E.FabricationError):
        E.verify_observation(good, "| 1,376 |")


def test_verify_prose_rejects_number_not_in_cited_sentence():
    kept = {"state_facts": [], "claims": [], "events": [
        {"summary": "x", "when_printed": "", "magnitude_printed": "USD 99 million", "sids": [0]}]}
    with pytest.raises(E.FabricationError):
        E.verify_prose(kept, {0: "x"})


def test_no_estimation_missing_cells_yield_no_rows():
    out = extract_doc(_doc("Drewry Maritime Research"), [_table("| Route | Value |\n| A | N/A |\n| B | - |")])
    assert out["observations"] == []


def test_fixture_line_edge_time_charter():
    text = ("Some reported fixtures: **AUSTRALIAN**, blt 2008, 6,661 teu, geared, Fixed to SEACON for 11-13 months "
            "at USD 115,000 **AUSTRIAN**, blt 2009, 4,944 teu, geared, Fixed to EMIRATES for 10-12 months at USD 80,000")
    out = extract_doc(_doc("Banchero Costa"), [_prose(text)], FakeLinker({}))
    edges = out["gated"][0]["kept"]["state_facts"]
    assert [e["type"] for e in edges] == ["TIME_CHARTERED_TO", "TIME_CHARTERED_TO"]
    assert edges[0]["attrs_printed"] == [{"key": "period_months", "value_as_printed": "11-13 months"},
                                         {"key": "rate_usd_day", "value_as_printed": "USD 115,000"}]
    assert edges[1]["dst"] == "company:new:emirates"
