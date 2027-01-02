// Authoritative Scenario Snapshots Bundle
window.SCENARIO_SNAPSHOTS = {
  bdry: {
  "schema_version": "1.0.0",
  "generation_timestamp_utc": "2027-01-02T12:02:51.758216+00:00",
  "fund_symbol": "BDRY",
  "contract_spec_version": "2026.08.14-VERIFIED-V1",
  "holdings_snapshot_as_of_date": "2026-12-31",
  "is_official_as_of_date": true,
  "date_sourcing": "OFFICIAL_SOURCE_DISCLOSED",
  "source_urls": [
    "https://amplifyetfs.com/bdry-holdings/"
  ],
  "source_hashes": {
    "expected_registry_sha256": "30532a3e6a8d19491b9f407beacad8921efc5b3c341ec920883ae3ee78ae7d82",
    "computed_archive_sha256": "30532a3e6a8d19491b9f407beacad8921efc5b3c341ec920883ae3ee78ae7d82"
  },
  "provenance": {
    "official_source_url": "https://amplifyetfs.com/bdry-holdings/",
    "raw_source_path": "data/etf/raw_sources/amplify_master_2026-12-31.csv",
    "raw_source_sha256": "1673f8df4f8aa7e65319bc80ecaca80dae9eb6d76034e41652778b2d127f81e3",
    "immutable_archive_path": "data/etf/raw_holdings/BDRY/2026-12-31.csv",
    "expected_registry_sha256": "30532a3e6a8d19491b9f407beacad8921efc5b3c341ec920883ae3ee78ae7d82",
    "computed_archive_sha256": "30532a3e6a8d19491b9f407beacad8921efc5b3c341ec920883ae3ee78ae7d82",
    "snapshot_content_sha256": "ba77384c518034b99a14b31c4de353d4a5c3f783edbc81803c9868b1731b694f",
    "manifest_snapshot_sha256": "ba77384c518034b99a14b31c4de353d4a5c3f783edbc81803c9868b1731b694f",
    "provenance_verified": true,
    "provenance_status": "VERIFIED_OFFICIAL_ARCHIVE"
  },
  "freshness_state": {
    "business_day_age": 1,
    "is_fresh": true,
    "max_freshness_limit_bdays": 3,
    "reference_time_utc": "2027-01-02T12:02:51.758216+00:00"
  },
  "baseline": {
    "as_of_date": "2026-12-31",
    "is_contemporaneous": true,
    "total_nav_dollars": 32335669.24,
    "shares_outstanding": 2075040,
    "nav_per_share": 15.5832,
    "market_price": 15.55,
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
      "price": 35579.0,
      "product_code": "CWF / C5T (SGX), C5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 680",
      "route_class": "Capesize",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 5692640.0
    },
    {
      "contract_name": "Capesize 5TC 180kt Timecharter Average M Feb 27",
      "ticker": "C5TCM G27 GFII INDEX",
      "cusip": "C5TCM G27",
      "lots": 160.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 29864.0,
      "product_code": "CWF / C5T (SGX), C5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 680",
      "route_class": "Capesize",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 4778240.0
    },
    {
      "contract_name": "Capesize 5TC 180kt Timecharter Average M Mar 27",
      "ticker": "C5TCM H27 GFII INDEX",
      "cusip": "C5TCM H27",
      "lots": 160.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 32929.0,
      "product_code": "CWF / C5T (SGX), C5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 680",
      "route_class": "Capesize",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 5268640.0
    },
    {
      "contract_name": "Panamax 5TC FFA 82kt Timecharter Average M Jan 27",
      "ticker": "P5TCM F27 FISF INDEX",
      "cusip": "P5TCM F27",
      "lots": 225.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 19782.0,
      "product_code": "P4T / P5T (SGX), P5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 681",
      "route_class": "Panamax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 4450950.0
    },
    {
      "contract_name": "Panamax 5TC FFA 82kt Timecharter Average M Feb 27",
      "ticker": "P5TCM G27 COMT INDEX",
      "cusip": "P5TCM G27",
      "lots": 225.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 18764.0,
      "product_code": "P4T / P5T (SGX), P5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 681",
      "route_class": "Panamax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 4221900.0
    },
    {
      "contract_name": "Panamax 5TC FFA 82kt Timecharter Average M Mar 27",
      "ticker": "P5TCM H27 GFII INDEX",
      "cusip": "P5TCM H27",
      "lots": 225.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 20736.0,
      "product_code": "P4T / P5T (SGX), P5 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 681",
      "route_class": "Panamax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 4665600.0
    },
    {
      "contract_name": "Supramax 58 TC FFA 58kt Timecharter Average M Jan 27",
      "ticker": "S58FM F27 FISF INDEX",
      "cusip": "S58FM F27",
      "lots": 50.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 19375.0,
      "product_code": "S10 / S5T (SGX), S1 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 682",
      "route_class": "Supramax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 968750.0
    },
    {
      "contract_name": "Supramax 58 TC FFA 58kt Timecharter Average M Feb 27",
      "ticker": "S58FM G27 GFII INDEX",
      "cusip": "S58FM G27",
      "lots": 50.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 18339.0,
      "product_code": "S10 / S5T (SGX), S1 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 682",
      "route_class": "Supramax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 916950.0
    },
    {
      "contract_name": "Supramax 58 TC FFA 58kt Timecharter Average M Mar 27",
      "ticker": "S58FM H27 GFII INDEX",
      "cusip": "S58FM H27",
      "lots": 50.0,
      "multiplier": 1.0,
      "multiplier_unit": "Calendar Day of Time Charter (1 USD/day)",
      "price": 19311.0,
      "product_code": "S10 / S5T (SGX), S1 (CME)",
      "rulebook_ref": "SGX-DC Clearing Rules Chapter 8 / SGX Freight Product Manual; CME NYMEX Chapter 682",
      "route_class": "Supramax",
      "exchange": "SGX-DC (Singapore Exchange) / CME ClearPort / ICE Clear Europe",
      "position_notional": 965550.0
    }
  ]
},
  bwet: {
  "schema_version": "1.0.0",
  "generation_timestamp_utc": "2027-01-02T12:02:51.838281+00:00",
  "fund_symbol": "BWET",
  "contract_spec_version": "2026.08.14-VERIFIED-V1",
  "holdings_snapshot_as_of_date": "2026-12-31",
  "is_official_as_of_date": true,
  "date_sourcing": "OFFICIAL_SOURCE_DISCLOSED",
  "source_urls": [
    "https://amplifyetfs.com/bwet-holdings/"
  ],
  "source_hashes": {
    "expected_registry_sha256": "eb11c365d791fb1f1ae7b0220236a63f92ca4c726072d0defb81acd5eae094b8",
    "computed_archive_sha256": "eb11c365d791fb1f1ae7b0220236a63f92ca4c726072d0defb81acd5eae094b8"
  },
  "provenance": {
    "official_source_url": "https://amplifyetfs.com/bwet-holdings/",
    "raw_source_path": "data/etf/raw_sources/amplify_master_2026-12-31.csv",
    "raw_source_sha256": "1673f8df4f8aa7e65319bc80ecaca80dae9eb6d76034e41652778b2d127f81e3",
    "immutable_archive_path": "data/etf/raw_holdings/BWET/2026-12-31.csv",
    "expected_registry_sha256": "eb11c365d791fb1f1ae7b0220236a63f92ca4c726072d0defb81acd5eae094b8",
    "computed_archive_sha256": "eb11c365d791fb1f1ae7b0220236a63f92ca4c726072d0defb81acd5eae094b8",
    "snapshot_content_sha256": "b575435015ae5eb840031d112bb8447d4960b8a4dbe01360a3eb81c9717870eb",
    "manifest_snapshot_sha256": "b575435015ae5eb840031d112bb8447d4960b8a4dbe01360a3eb81c9717870eb",
    "provenance_verified": true,
    "provenance_status": "VERIFIED_OFFICIAL_ARCHIVE"
  },
  "freshness_state": {
    "business_day_age": 1,
    "is_fresh": true,
    "max_freshness_limit_bdays": 3,
    "reference_time_utc": "2027-01-02T12:02:51.838281+00:00"
  },
  "baseline": {
    "as_of_date": "2026-12-31",
    "is_contemporaneous": true,
    "total_nav_dollars": 105133685.43,
    "shares_outstanding": 125100,
    "nav_per_share": 840.3972,
    "market_price": 854.42,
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
      "price": 163.276,
      "product_code": "TL (Monthly Futures), TLB (BALMO)",
      "rulebook_ref": "NYMEX Rulebook Chapter 684 (\"Freight Route TD3C (Baltic) Futures\")",
      "route_class": "VLCC",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 27756920.000000004
    },
    {
      "contract_name": "TD3C FFA 270kt Middle East Gulf to China USD/MT M Feb 27",
      "ticker": "DD3CM G27 INDEX",
      "cusip": "DD3CM G27",
      "lots": 180.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 148.526,
      "product_code": "TL (Monthly Futures), TLB (BALMO)",
      "rulebook_ref": "NYMEX Rulebook Chapter 684 (\"Freight Route TD3C (Baltic) Futures\")",
      "route_class": "VLCC",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 26734680.0
    },
    {
      "contract_name": "TD3C FFA 270kt Middle East Gulf to China USD/MT Mar 27",
      "ticker": "DD3CM H27 INDEX",
      "cusip": "DD3CM H27",
      "lots": 180.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 133.598,
      "product_code": "TL (Monthly Futures), TLB (BALMO)",
      "rulebook_ref": "NYMEX Rulebook Chapter 684 (\"Freight Route TD3C (Baltic) Futures\")",
      "route_class": "VLCC",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 24047640.000000004
    },
    {
      "contract_name": "TD20 FFA 130kt West Africa to Continent USD/MT M Jan 27",
      "ticker": "DD20M F27 INDEX",
      "cusip": "DD20M F27",
      "lots": 90.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 62.0,
      "product_code": "T2D (Monthly Futures), T2B (BALMO), T2M (Mini)",
      "rulebook_ref": "NYMEX Rulebook Chapter 944 (\"Freight Route TD20 (Baltic) Futures\")",
      "route_class": "Suezmax",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 5580000.0
    },
    {
      "contract_name": "TD20 FFA 130kt West Africa to Continent USD/MT M Feb 27",
      "ticker": "DD20M G27 INDEX",
      "cusip": "DD20M G27",
      "lots": 90.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 57.802,
      "product_code": "T2D (Monthly Futures), T2B (BALMO), T2M (Mini)",
      "rulebook_ref": "NYMEX Rulebook Chapter 944 (\"Freight Route TD20 (Baltic) Futures\")",
      "route_class": "Suezmax",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 5202180.0
    },
    {
      "contract_name": "TD20 FFA 130kt West Africa to Continent USD/MT M Mar 27",
      "ticker": "DD20M H27 INDEX",
      "cusip": "DD20M H27",
      "lots": 90.0,
      "multiplier": 1000.0,
      "multiplier_unit": "1,000 Metric Tons (MT) of Crude Oil Cargo",
      "price": 44.61,
      "product_code": "T2D (Monthly Futures), T2B (BALMO), T2M (Mini)",
      "rulebook_ref": "NYMEX Rulebook Chapter 944 (\"Freight Route TD20 (Baltic) Futures\")",
      "route_class": "Suezmax",
      "exchange": "NYMEX (New York Mercantile Exchange) / CME ClearPort",
      "position_notional": 4014900.0
    }
  ]
}
};
