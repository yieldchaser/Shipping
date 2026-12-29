// Authoritative Scenario Snapshots Bundle
window.SCENARIO_SNAPSHOTS = {
  bdry: {
  "schema_version": "1.0.0",
  "generation_timestamp_utc": "2026-12-29T21:26:47.669371+00:00",
  "fund_symbol": "BDRY",
  "contract_spec_version": "2026.08.14-VERIFIED-V1",
  "holdings_snapshot_as_of_date": "2026-12-29",
  "is_official_as_of_date": true,
  "date_sourcing": "OFFICIAL_SOURCE_DISCLOSED",
  "source_urls": [
    "https://amplifyetfs.com/bdry-holdings/"
  ],
  "source_hashes": {
    "expected_registry_sha256": "5d4c3458df44c9471a030d2bd6d499da7d60701cbfe4511a880b45281549a826",
    "computed_archive_sha256": "5d4c3458df44c9471a030d2bd6d499da7d60701cbfe4511a880b45281549a826"
  },
  "provenance": {
    "official_source_url": "https://amplifyetfs.com/bdry-holdings/",
    "raw_source_path": "data/etf/raw_sources/amplify_master_2026-12-29.csv",
    "raw_source_sha256": "c5fc181c605c2ccdde186dc68db92af17218d19ba14b2cef3bc01716d2021a14",
    "immutable_archive_path": "data/etf/raw_holdings/BDRY/2026-12-29.csv",
    "expected_registry_sha256": "5d4c3458df44c9471a030d2bd6d499da7d60701cbfe4511a880b45281549a826",
    "computed_archive_sha256": "5d4c3458df44c9471a030d2bd6d499da7d60701cbfe4511a880b45281549a826",
    "snapshot_content_sha256": "cfbf782887ba01c0fb8abf96aaa565ea20b61756d0bbef67335bd6c003256761",
    "manifest_snapshot_sha256": "cfbf782887ba01c0fb8abf96aaa565ea20b61756d0bbef67335bd6c003256761",
    "provenance_verified": true,
    "provenance_status": "VERIFIED_OFFICIAL_ARCHIVE"
  },
  "freshness_state": {
    "business_day_age": 0,
    "is_fresh": true,
    "max_freshness_limit_bdays": 3,
    "reference_time_utc": "2026-12-29T21:26:47.669371+00:00"
  },
  "baseline": {
    "as_of_date": "2026-12-29",
    "is_contemporaneous": true,
    "total_nav_dollars": 31010590.5,
    "shares_outstanding": 2075040,
    "nav_per_share": 14.9446,
    "market_price": 14.41,
    "source_description": "Official Amplified Disclosures & CFTC Statements"
  },
  "positions": [
    {
      "contract_name": "Capesize 5TC 180kt Timecharter Average M Jan 27",
      "ticker": "C5TCM F27 FISF INDEX",
      "cusip": "C5TCM F27",
      "lots": 160.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 34329.0,
      "product_code": "CWF / C5T (SGX), C5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 680",
      "route_class": "Capesize",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 5492640.0
    },
    {
      "contract_name": "Capesize 5TC 180kt Timecharter Average M Feb 27",
      "ticker": "C5TCM G27 GFII INDEX",
      "cusip": "C5TCM G27",
      "lots": 160.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 28489.0,
      "product_code": "CWF / C5T (SGX), C5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 680",
      "route_class": "Capesize",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 4558240.0
    },
    {
      "contract_name": "Capesize 5TC 180kt Timecharter Average M Mar 27",
      "ticker": "C5TCM H27 GFII INDEX",
      "cusip": "C5TCM H27",
      "lots": 160.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 32093.0,
      "product_code": "CWF / C5T (SGX), C5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 680",
      "route_class": "Capesize",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 5134880.0
    },
    {
      "contract_name": "Panamax 5TC FFA 82kt Timecharter Average M Jan 27",
      "ticker": "P5TCM F27 FISF INDEX",
      "cusip": "P5TCM F27",
      "lots": 225.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 18914.0,
      "product_code": "P4T / P5T (SGX), P5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 681",
      "route_class": "Panamax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 4255650.0
    },
    {
      "contract_name": "Panamax 5TC FFA 82kt Timecharter Average M Feb 27",
      "ticker": "P5TCM G27 COMT INDEX",
      "cusip": "P5TCM G27",
      "lots": 225.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 17796.0,
      "product_code": "P4T / P5T (SGX), P5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 681",
      "route_class": "Panamax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 4004100.0
    },
    {
      "contract_name": "Panamax 5TC FFA 82kt Timecharter Average M Mar 27",
      "ticker": "P5TCM H27 GFII INDEX",
      "cusip": "P5TCM H27",
      "lots": 225.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 20014.0,
      "product_code": "P4T / P5T (SGX), P5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 681",
      "route_class": "Panamax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 4503150.0
    },
    {
      "contract_name": "Supramax 58 TC FFA 58kt Timecharter Average M Jan 27",
      "ticker": "S58FM F27 FISF INDEX",
      "cusip": "S58FM F27",
      "lots": 50.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 18720.0,
      "product_code": "S10 / S5T (SGX), S1 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 682",
      "route_class": "Supramax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 936000.0
    },
    {
      "contract_name": "Supramax 58 TC FFA 58kt Timecharter Average M Feb 27",
      "ticker": "S58FM G27 GFII INDEX",
      "cusip": "S58FM G27",
      "lots": 50.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 17659.0,
      "product_code": "S10 / S5T (SGX), S1 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 682",
      "route_class": "Supramax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 882950.0
    },
    {
      "contract_name": "Supramax 58 TC FFA 58kt Timecharter Average M Mar 27",
      "ticker": "S58FM H27 GFII INDEX",
      "cusip": "S58FM H27",
      "lots": 50.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 18813.0,
      "product_code": "S10 / S5T (SGX), S1 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 682",
      "route_class": "Supramax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 940650.0
    }
  ]
},
  bwet: {
  "schema_version": "1.0.0",
  "generation_timestamp_utc": "2026-12-29T21:26:47.669371+00:00",
  "fund_symbol": "BWET",
  "contract_spec_version": "2026.08.14-VERIFIED-V1",
  "holdings_snapshot_as_of_date": "2026-12-29",
  "is_official_as_of_date": true,
  "date_sourcing": "OFFICIAL_SOURCE_DISCLOSED",
  "source_urls": [
    "https://amplifyetfs.com/bwet-holdings/"
  ],
  "source_hashes": {
    "expected_registry_sha256": "deb9f7c75a7f83be9010ea670824b85f1a7a947720e3931391eaf1f1df1f2e10",
    "computed_archive_sha256": "deb9f7c75a7f83be9010ea670824b85f1a7a947720e3931391eaf1f1df1f2e10"
  },
  "provenance": {
    "official_source_url": "https://amplifyetfs.com/bwet-holdings/",
    "raw_source_path": "data/etf/raw_sources/amplify_master_2026-12-29.csv",
    "raw_source_sha256": "c5fc181c605c2ccdde186dc68db92af17218d19ba14b2cef3bc01716d2021a14",
    "immutable_archive_path": "data/etf/raw_holdings/BWET/2026-12-29.csv",
    "expected_registry_sha256": "deb9f7c75a7f83be9010ea670824b85f1a7a947720e3931391eaf1f1df1f2e10",
    "computed_archive_sha256": "deb9f7c75a7f83be9010ea670824b85f1a7a947720e3931391eaf1f1df1f2e10",
    "snapshot_content_sha256": "ee8c758d5a5c138d313a3d30ccc2ab63c9e053fac9d231df11c72b302c32b88f",
    "manifest_snapshot_sha256": "ee8c758d5a5c138d313a3d30ccc2ab63c9e053fac9d231df11c72b302c32b88f",
    "provenance_verified": true,
    "provenance_status": "VERIFIED_OFFICIAL_ARCHIVE"
  },
  "freshness_state": {
    "business_day_age": 0,
    "is_fresh": true,
    "max_freshness_limit_bdays": 3,
    "reference_time_utc": "2026-12-29T21:26:47.669371+00:00"
  },
  "baseline": {
    "as_of_date": "2026-12-29",
    "is_contemporaneous": true,
    "total_nav_dollars": 95573191.69,
    "shares_outstanding": 125100,
    "nav_per_share": 763.9744,
    "market_price": 749.01,
    "source_description": "Official Amplified Disclosures & CFTC Statements"
  },
  "positions": [
    {
      "contract_name": "TD3C FFA 270kt Middle East Gulf to China USD/MT M Jan 27",
      "ticker": "DD3CM F27 INDEX",
      "cusip": "DD3CM F27",
      "lots": 170.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 154.389,
      "product_code": "TL (Monthly Futures), TLB (BALMO)",
      "rulebook_ref": "NYMEX Rulebook Chapter 684 (\"Freight Route TD3C (Baltic) Futures\")",
      "route_class": "VLCC",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 26246130.0
    },
    {
      "contract_name": "TD3C FFA 270kt Middle East Gulf to China USD/MT M Feb 27",
      "ticker": "DD3CM G27 INDEX",
      "cusip": "DD3CM G27",
      "lots": 180.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 144.3,
      "product_code": "TL (Monthly Futures), TLB (BALMO)",
      "rulebook_ref": "NYMEX Rulebook Chapter 684 (\"Freight Route TD3C (Baltic) Futures\")",
      "route_class": "VLCC",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 25974000.000000004
    },
    {
      "contract_name": "TD3C FFA 270kt Middle East Gulf to China USD/MT Mar 27",
      "ticker": "DD3CM H27 INDEX",
      "cusip": "DD3CM H27",
      "lots": 180.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 131.487,
      "product_code": "TL (Monthly Futures), TLB (BALMO)",
      "rulebook_ref": "NYMEX Rulebook Chapter 684 (\"Freight Route TD3C (Baltic) Futures\")",
      "route_class": "VLCC",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 23667660.0
    },
    {
      "contract_name": "TD20 FFA 130kt West Africa to Continent USD/MT M Jan 27",
      "ticker": "DD20M F27 INDEX",
      "cusip": "DD20M F27",
      "lots": 90.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 57.743,
      "product_code": "T2D (Monthly Futures), T2B (BALMO), T2M (Mini)",
      "rulebook_ref": "NYMEX Rulebook Chapter 944 (\"Freight Route TD20 (Baltic) Futures\")",
      "route_class": "Suezmax",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 5196870.0
    },
    {
      "contract_name": "TD20 FFA 130kt West Africa to Continent USD/MT M Feb 27",
      "ticker": "DD20M G27 INDEX",
      "cusip": "DD20M G27",
      "lots": 90.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 52.157,
      "product_code": "T2D (Monthly Futures), T2B (BALMO), T2M (Mini)",
      "rulebook_ref": "NYMEX Rulebook Chapter 944 (\"Freight Route TD20 (Baltic) Futures\")",
      "route_class": "Suezmax",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 4694130.0
    },
    {
      "contract_name": "TD20 FFA 130kt West Africa to Continent USD/MT M Mar 27",
      "ticker": "DD20M H27 INDEX",
      "cusip": "DD20M H27",
      "lots": 90.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 43.898,
      "product_code": "T2D (Monthly Futures), T2B (BALMO), T2M (Mini)",
      "rulebook_ref": "NYMEX Rulebook Chapter 944 (\"Freight Route TD20 (Baltic) Futures\")",
      "route_class": "Suezmax",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 3950820.0
    }
  ]
}
};
