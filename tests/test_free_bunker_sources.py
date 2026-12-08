#!/usr/bin/env python3
"""Unit tests for multi-source public bunker extractors and store precedence."""

from datetime import datetime, timezone

from bunker_pipeline.extractors.free_bunker_sources import (
    BFP_DIGEST_PORT_CODES,
    BFP_ESTIMATE_PORT_SLUGS,
    BFP_PORT_SLUGS,
    BULUGO_JSON_NAME_TO_CODE,
    BULUGO_PORT_SLUGS,
    CPC_PORT_MAP,
    MABUX_PORT_CODES,
    OILMONSTER_PORT_CODES,
    SB_PORT_CHART_CODES,
    parse_bfp_estimate_html,
    parse_bfp_market_digest_html,
    parse_bfp_port_html,
    parse_bulugo_port_html,
    parse_bulugo_prices_json,
    parse_cpc_taiwan_xml,
    parse_mabux_region_html,
    parse_oilmonster_region_html,
    parse_sb_port_chart_html,
)
from bunker_pipeline.storage.incremental_store import IncrementalBunkerStore


def test_secondary_sources_disjoint_from_sb_port_chart():
    assert not (SB_PORT_CHART_CODES & set(BFP_PORT_SLUGS))
    assert not (SB_PORT_CHART_CODES & set(BFP_ESTIMATE_PORT_SLUGS))
    assert not (SB_PORT_CHART_CODES & set(BULUGO_PORT_SLUGS))
    assert not (SB_PORT_CHART_CODES & set(BULUGO_JSON_NAME_TO_CODE.values()))
    assert not (SB_PORT_CHART_CODES & set(OILMONSTER_PORT_CODES.values()))
    assert not (SB_PORT_CHART_CODES & set(BFP_DIGEST_PORT_CODES.values()))
    assert not (SB_PORT_CHART_CODES & set(MABUX_PORT_CODES.values()))
    cpc_codes = {c for codes in CPC_PORT_MAP.values() for c in codes}
    assert not (SB_PORT_CHART_CODES & cpc_codes)


def test_parse_sb_port_chart_html():
    html = """
    <script>
    const PORT_CHART = {
      "VLSFO": [[1796515200000, 659.5], [1796601600000, 661.0]],
      "IFO380": [[1796601600000, 545.5]],
      "SS": [[1796601600000, 115.5]],
      "LNG-380e": [[1796601600000, 720.0]]
    };
    </script>
    """
    recs = parse_sb_port_chart_html(html, "BE ANR", "Antwerp", since="2026-12-07")
    by_grade = {(r["observation_date"], r["grade"]): r["price_usd"] for r in recs}
    assert by_grade == {
        ("2026-12-07", "VLSFO"): 661.0,
        ("2026-12-07", "IFO380"): 545.5,
        ("2026-12-07", "SS"): 115.5,
        ("2026-12-07", "LNG380E"): 720.0,
    }


def test_parse_bfp_port_html_spot_and_weekly():
    html = """
    <table>
      <tr><th>Grade</th><th>USD / MT</th><th>Updated</th></tr>
      <tr><td>VLSFO</td><td>$ 938</td><td>2026-12-07</td></tr>
      <tr><td>HSFO</td><td>—</td><td>2026-12-07</td></tr>
      <tr><td>MGO</td><td>$ 1,589</td><td>2026-12-07</td></tr>
    </table>
    <table>
      <tr><th>Week of</th><th>VLSFO</th><th>MGO</th></tr>
      <tr><td>2026-12-07</td><td>$ 938</td><td>$ 1589</td></tr>
      <tr><td>2026-11-30</td><td>$ 913</td><td>$ 1685</td></tr>
      <tr><td>Low – high</td><td>$898–938</td><td>$1589–1868</td></tr>
    </table>
    """
    recs = parse_bfp_port_html(html, "AR BUE", "Buenos Aires", include_weekly=True)
    spot = [r for r in recs if r["source"] == "BunkerFuelPrices_Spot"]
    wk = [r for r in recs if r["source"] == "BunkerFuelPrices_Weekly"]
    assert {(r["grade"], r["price_usd"]) for r in spot} == {("VLSFO", 938.0), ("MGO", 1589.0)}
    assert {(r["observation_date"], r["grade"], r["price_usd"]) for r in wk} == {
        ("2026-12-07", "VLSFO", 938.0),
        ("2026-12-07", "MGO", 1589.0),
        ("2026-11-30", "VLSFO", 913.0),
        ("2026-11-30", "MGO", 1685.0),
    }


def test_parse_bulugo_port_html_and_json():
    html = """
    <p>Updated: <!-- -->08 Dec 2026, 13:01 CET</p>
    <table>
      <tr><th>Fuel Type</th><th>Price (USD/MT)</th><th>Low</th><th>High</th><th>Quote</th></tr>
      <tr><td>VLSFO</td><td>$813</td><td>$800</td><td>$825</td><td>Start quote chat</td></tr>
      <tr><td>IFO380</td><td>$610</td><td>$600</td><td>$620</td><td>Start quote chat</td></tr>
      <tr><td>HSFO</td><td>$599</td><td>$590</td><td>$605</td><td>Start quote chat</td></tr>
    </table>
    """
    recs = parse_bulugo_port_html(html, "KR PUS", "Busan")
    by_g = {r["grade"]: r for r in recs}
    assert by_g["VLSFO"]["observation_date"] == "2026-12-08"
    assert by_g["IFO380"]["price_usd"] == 599.0
    assert parse_bulugo_port_html("<table></table>", "KR PUS", "Busan") == []

    payload = """{
      "lastUpdated": "2026-12-08T14:01:24.000Z",
      "ports": [
        {"name": "Sikka", "country": "INDIA", "fuels": {"VLSFO": {"price": 910, "price_min": 900, "price_max": 920}}},
        {"name": "St. Petersburg", "country": "UNITED STATES", "fuels": {"VLSFO": {"price": 727}}}
      ]
    }"""
    jrecs = parse_bulugo_prices_json(payload, code_to_name={"IN SIK": "Sikka"})
    assert len(jrecs) == 1
    assert jrecs[0]["port_code"] == "IN SIK"
    assert jrecs[0]["price_usd"] == 910.0


def test_parse_cpc_taiwan_xml():
    xml = """<?xml version="1.0" encoding="utf-8"?>
    <Dataset>
      <Table>
        <Port>Keelung</Port><Unit>USD/MT</Unit>
        <GradeOfFuel>Marine Gas Oil</GradeOfFuel>
        <Spot>1110.0000</Spot><牌價生效日期>20261208</牌價生效日期>
      </Table>
      <Table>
        <Port>Hualien, Suao</Port><Unit>USD/MT</Unit>
        <GradeOfFuel>Low Sulfur Marine Residual Fuels MF-180(0.5%)</GradeOfFuel>
        <Spot>865.0000</Spot><牌價生效日期>20261208</牌價生效日期>
      </Table>
    </Dataset>"""
    recs = parse_cpc_taiwan_xml(xml, code_to_name={"TW KEL": "Keelung (Chilung)", "TW HUN": "Hualien", "TW SUO": "Suao"})
    assert {(r["port_code"], r["grade"], r["price_usd"], r["observation_date"]) for r in recs} == {
        ("TW KEL", "MGO", 1110.0, "2026-12-08"),
        ("TW HUN", "VLSFO", 865.0, "2026-12-08"),
        ("TW SUO", "VLSFO", 865.0, "2026-12-08"),
    }


def test_parse_oilmonster_region_html_filters_stale():
    html = """
    <table>
      <tr><th>Port / fuel</th><th>Price</th><th>Change</th><th>Week low – high</th><th>Month low – high</th><th>Date</th></tr>
      <tr><td>Vostochniy VLSFO</td><td>756.25</td><td>-12.75</td><td>756 811</td><td>750 822</td><td>8 Dec 2026 today</td></tr>
      <tr><td>Lisbon LSMGO 0.1%</td><td>1,264.00</td><td>-308</td><td>1264 1264</td><td>1264 1264</td><td>4 Dec 2026 4 days ago</td></tr>
      <tr><td>Durban MGO</td><td>647.00</td><td>0.00</td><td>647 647</td><td>647 647</td><td>17 Oct 2024 2.1 years ago</td></tr>
    </table>
    """
    recs = parse_oilmonster_region_html(html, code_to_name={"RU VYP": "Vostochny Port", "PT LIS": "Lisbon"})
    assert {(r["port_code"], r["grade"], r["observation_date"], r["price_usd"]) for r in recs} == {
        ("RU VYP", "VLSFO", "2026-12-08", 756.25),
        ("PT LIS", "LSMGO", "2026-12-04", 1264.0),
    }


def test_parse_bfp_market_digest_html():
    html = """
    <table>
      <tr><th>Port</th><th>Grade</th><th>USD / MT</th><th>Updated</th></tr>
      <tr><td>Zhoushan</td><td>VLSFO</td><td>$801</td><td>2026-12-08</td></tr>
      <tr><td>Singapore</td><td>VLSFO</td><td>$848</td><td>2026-12-08</td></tr>
    </table>
    """
    recs = parse_bfp_market_digest_html(html, code_to_name={"CN ZOS": "Zhoushan"})
    assert len(recs) == 1
    assert recs[0]["port_code"] == "CN ZOS"
    assert recs[0]["source"] == "BunkerFuelPrices_Digest"


def test_parse_mabux_region_html_skips_masked_and_maps_columns():
    html = """
    <table class="portTable">
      <thead>
        <tr><th colspan="2">Port</th><th>380HSFO</th><th>180HSFO</th><th>VLS FO</th><th>ULS FO</th><th>MGO</th><th>MGO LS</th><th>Date</th></tr>
      </thead>
      <tbody>
        <tr class="market">
          <td><a class="portName">Aberdeen (GB)</a></td>
          <td>XW</td>
          <td colspan="6">Register to view indications</td>
          <td>Dec 8</td>
        </tr>
        <tr class="market">
          <td><a class="portName">Cape Town ( ZA ) DBP</a></td>
          <td>DBP</td>
          <td>s/e</td><td></td><td>930.00</td><td></td><td></td><td>1 970.00</td>
          <td>Dec 8</td>
        </tr>
      </tbody>
    </table>
    """
    ref = datetime(2026, 12, 8, tzinfo=timezone.utc)
    recs = parse_mabux_region_html(html, code_to_name={"ZA CPT": "Cape Town"}, ref_date=ref)
    assert {(r["port_code"], r["observation_date"], r["grade"], r["price_usd"]) for r in recs} == {
        ("ZA CPT", "2026-12-08", "VLSFO", 930.0),
        ("ZA CPT", "2026-12-08", "LSMGO", 1970.0),
    }


def test_incremental_store_source_precedence(tmp_path):
    store = IncrementalBunkerStore(
        csv_path=str(tmp_path / "m.csv"),
        json_path=str(tmp_path / "m.json"),
    )
    sb_row = {
        "observation_date": "2026-10-23",
        "port_code": "CN SHA",
        "port_name": "Shanghai",
        "grade": "VLSFO",
        "delivery_term": "Prompt",
        "price_usd": 820.0,
        "source": "ShipAndBunker_RPC",
    }
    wk_row = {
        "observation_date": "2026-10-23",
        "port_code": "CN SHA",
        "port_name": "Shanghai",
        "grade": "VLSFO",
        "delivery_term": "Prompt",
        "price_usd": 999.0,
        "source": "BunkerFuelPrices_Weekly",
    }
    wk_new = {
        "observation_date": "2026-11-30",
        "port_code": "CN SHA",
        "port_name": "Shanghai",
        "grade": "VLSFO",
        "delivery_term": "Prompt",
        "price_usd": 845.0,
        "source": "BunkerFuelPrices_Weekly",
    }
    store.ingest_records([sb_row])
    store.ingest_records([wk_row, wk_new])
    df = store.load_master_df()
    assert len(df) == 2
    oct_row = df[df["observation_date"] == "2026-10-23"].iloc[0]
    assert float(oct_row["price_usd"]) == 820.0
    assert oct_row["source"] == "ShipAndBunker_RPC"


def test_drop_implausible_vlsfo():
    from bunker_pipeline.extractors.free_bunker_sources import drop_implausible_vlsfo

    def rec(port, grade, px, src="Bulugo", d="2026-12-08"):
        return {"port_code": port, "port_name": port, "observation_date": d, "grade": grade,
                "price_usd": px, "source": src}

    recs = [
        rec("EE TLL", "VLSFO", 493.0), rec("EE TLL", "IFO380", 493.0), rec("EE TLL", "MGO", 1383.25),
        rec("EE MUU", "VLSFO", 573.0), rec("EE MUU", "MGO", 1381.25),
        rec("NL RTM", "VLSFO", 663.0), rec("NL RTM", "IFO380", 559.5), rec("NL RTM", "MGO", 1015.0),
        rec("XX SB", "VLSFO", 400.0, src="ShipAndBunker_PORT_CHART"), rec("XX SB", "MGO", 1400.0),
    ]
    kept = {(r["port_code"], r["grade"]) for r in drop_implausible_vlsfo(recs)}
    assert ("EE TLL", "VLSFO") not in kept          # VLSFO at IFO380
    assert ("EE MUU", "VLSFO") in kept              # low vs MGO alone is not enough (Baltic MGO is high)
    assert ("NL RTM", "VLSFO") in kept              # real quote
    assert ("XX SB", "VLSFO") in kept               # Ship & Bunker rows are never dropped
    assert ("EE TLL", "MGO") in kept and ("EE TLL", "IFO380") in kept


def test_parse_bfp_estimate_html_and_precedence(tmp_path):
    est_html = """
    <html><body>
      <div>Estimated · VLSFO · not observed at Dalian</div>
      <div><span>$</span><span>815</span><span>–$</span><span>883</span><span>/MT</span></div>
      <table>
        <tr><th>Port</th><th>Distance, nm</th><th>VLSFO $/MT</th><th>Updated</th></tr>
        <tr><td>Qingdao</td><td>183</td><td>$ 879</td><td>2026-12-08</td></tr>
        <tr><td>Busan</td><td>424</td><td>$ 810</td><td>2026-12-07</td></tr>
      </table>
    </body></html>
    """
    recs = parse_bfp_estimate_html(est_html, "CN DLC", "Dalian")
    assert len(recs) == 1
    r = recs[0]
    assert r["observation_date"] == "2026-12-08"
    assert r["grade"] == "VLSFO"
    assert r["price_usd"] == 849.0
    assert r["low_usd"] == 815.0
    assert r["high_usd"] == 883.0
    assert r["source"] == "BunkerFuelPrices_Estimate"

    # Observed spot pages must not emit estimates
    assert parse_bfp_estimate_html("<html><body>VLSFO | $800/MT</body></html>", "CN DLC", "Dalian") == []

    # Higher-rank observed quote on same date must overwrite estimate
    store = IncrementalBunkerStore(csv_path=str(tmp_path / "m.csv"), json_path=str(tmp_path / "m.json"))
    store.ingest_records(recs)
    store.ingest_records([{
        "observation_date": "2026-12-08",
        "port_code": "CN DLC",
        "port_name": "Dalian",
        "grade": "VLSFO",
        "delivery_term": "Prompt",
        "price_usd": 860.0,
        "source": "OilMonster",
    }])
    df = store.load_master_df()
    assert len(df) == 1
    assert df.iloc[0]["source"] == "OilMonster"
    assert float(df.iloc[0]["price_usd"]) == 860.0
