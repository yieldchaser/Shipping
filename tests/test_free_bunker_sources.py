#!/usr/bin/env python3
"""Unit tests for multi-source public bunker extractors and store precedence."""

from datetime import datetime, timezone

from bunker_pipeline.extractors.free_bunker_sources import (
    BFP_PORT_SLUGS,
    BULUGO_PORT_SLUGS,
    MABUX_PORT_CODES,
    SB_PORT_CHART_CODES,
    parse_bfp_port_html,
    parse_bulugo_port_html,
    parse_mabux_region_html,
    parse_sb_port_chart_html,
)
from bunker_pipeline.storage.incremental_store import IncrementalBunkerStore


def test_secondary_sources_disjoint_from_sb_port_chart():
    assert not (SB_PORT_CHART_CODES & set(BFP_PORT_SLUGS))
    assert not (SB_PORT_CHART_CODES & set(BULUGO_PORT_SLUGS))
    assert not (SB_PORT_CHART_CODES & set(MABUX_PORT_CODES.values()))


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


def test_parse_bulugo_port_html_requires_date_and_prefers_hsfo():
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
    assert by_g["VLSFO"]["low_usd"] == 800.0
    assert by_g["VLSFO"]["high_usd"] == 825.0
    assert by_g["IFO380"]["price_usd"] == 599.0
    assert parse_bulugo_port_html("<table></table>", "KR PUS", "Busan") == []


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
