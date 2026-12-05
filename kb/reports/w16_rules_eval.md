# W16 deterministic extraction: rules vs LLM/CSV gold

Generated 2026-12-06 01:17. Docs published >= 2026-01-01; gold = CSV-derived `observation` rows and LLM `edge`/`event`/`claim` rows from kb.duckdb (read once, exported to parquet).

Match rules: observations = same doc, value within 0.5%, period within 10 days of the rule period or of the document date (one-to-one). LLM rows = same chunk, overlapping sentence ids, same row kind.
Gold-covered tables = rule tables (chunks) where at least one value matches a gold observation; precision there excludes tables the CI series never covered (not necessarily wrong, simply no gold). 
Recall is measured on gold observations dated within 31 days of the document and whose number is printed in the document's own text ("gold in text" = that share); values only in charts/PDF/CSV history cannot be extracted without fabricating. Gold observations come from CSV series built by CI, not only from the markdown tables, so unmatched rule rows are not necessarily wrong; fabrication is excluded separately (every number asserted verbatim in code; `fab` = rows dropped by that assertion, must be 0).

| publisher | type | docs | gold obs | rule obs | obs recall (text-supported gold) | gold in text | obs precision (all) | obs precision (gold-covered tables) | edge R/P | event R/P | claim R/P | fab |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|---:|
| Intermodal Shipbrokers | broker_weekly | 8 | 6896 | 6304 | 1.00 | 1.00 | 0.77 | 0.77 | 0.14/0.30 (36) | 0.22/0.17 (37) | 0.46/0.11 (56) | 0 |
| Metals Market Index (MMi) | broker_daily | 8 | 6439 | 6250 | 0.99 | 1.00 | 0.80 | 0.91 | n/a/n/a (0) | 0.37/0.78 (19) | 0.65/0.43 (20) | 0 |
| Drewry Maritime Research | broker_weekly | 8 | 5235 | 162 | 0.60 | 0.02 | 0.46 | 0.77 | n/a/n/a (0) | 0.64/0.71 (28) | 0.69/0.59 (29) | 0 |
| Banchero Costa | broker_weekly | 8 | 4718 | 7113 | 1.00 | 0.98 | 0.66 | 0.66 | 0.16/0.79 (92) | 0.29/0.41 (284) | 0.54/0.27 (188) | 0 |
| Star Asia Shipbroking | broker_weekly | 8 | 2043 | 2248 | 0.92 | 0.91 | 0.57 | 0.71 | n/a/n/a (0) | 0.38/0.45 (226) | 0.61/0.40 (202) | 0 |
| VesselsValue (via Hellenic Shipping News) | broker_weekly | 8 | 1398 | 863 | 1.00 | 0.93 | 0.84 | 0.97 | 1.00/1.00 (2) | 0.11/0.50 (9) | 0.46/0.56 (24) | 0 |
| Shanghai Metals Market (SMM) | broker_daily | 8 | 1173 | 1283 | 0.98 | 1.00 | 0.86 | 0.87 | n/a/n/a (0) | 0.35/0.57 (130) | 0.57/0.27 (84) | 0 |
| Agora Shipbroking Corporation | broker_weekly | 8 | 1128 | 1179 | 1.00 | 1.00 | 0.96 | 1.00 | n/a/n/a (0) | n/a/n/a (0) | n/a/0.00 (0) | 0 |
| Xclusiv Shipbrokers Inc. | broker_weekly | 8 | 928 | 4526 | 1.00 | 1.00 | 0.28 | 0.31 | 0.21/0.50 (19) | 0.49/0.17 (65) | 0.36/0.10 (44) | 0 |
| Advanced Shipping & Trading | broker_weekly | 8 | 832 | 2226 | 1.00 | 1.00 | 0.41 | 0.56 | 0.03/1.00 (68) | 0.67/0.67 (3) | n/a/0.00 (0) | 0 |
| Seasure Shipbroking (Blue Report, valuations by VesselsValue) | broker_weekly | 8 | 631 | 1161 | 0.95 | 1.00 | 0.55 | 0.57 | n/a/n/a (0) | n/a/n/a (0) | n/a/n/a (0) | 0 |
| Gibson Shipbrokers | broker_weekly | 8 | 588 | 3193 | 1.00 | 1.00 | 0.20 | 0.62 | 0.00/n/a (4) | 0.17/0.52 (152) | 0.51/0.34 (167) | 0 |
| SSY (Simpson Spence Young) | broker_weekly | 8 | 400 | 360 | 0.99 | 0.81 | 0.90 | 0.92 | n/a/n/a (0) | n/a/n/a (0) | n/a/n/a (0) | 0 |
| Affinity Shipbrokers | broker_weekly | 8 | 368 | 368 | 1.00 | 1.00 | 1.00 | 1.00 | n/a/n/a (0) | 0.12/0.24 (64) | 0.72/0.32 (68) | 0 |
| Athenian Shipbrokers S.A. | broker_weekly | 8 | 223 | 350 | 1.00 | 1.00 | 0.64 | 0.64 | n/a/n/a (0) | n/a/n/a (0) | n/a/n/a (0) | 0 |
| Alibra Shipping Limited | broker_weekly | 8 | 212 | 220 | 1.00 | 1.00 | 0.96 | 1.00 | n/a/n/a (0) | n/a/n/a (0) | n/a/n/a (0) | 0 |
| Best Oasis Limited | broker_weekly | 8 | 118 | 397 | 0.96 | 1.00 | 0.31 | 0.64 | n/a/n/a (0) | 0.18/0.62 (28) | 0.51/0.55 (45) | 0 |
| Poten & Partners | broker_weekly | 8 | 99 | 124 | 1.00 | 1.00 | 0.80 | 0.92 | n/a/n/a (0) | 0.37/0.43 (41) | 0.50/0.34 (42) | 0 |
| Breakwave Advisors | broker_weekly | 8 | 88 | 114 | 1.00 | 1.00 | 0.78 | 0.99 | n/a/n/a (0) | 0.29/0.47 (24) | 0.55/0.47 (38) | 0 |
| GMS Inc. | broker_weekly | 8 | 48 | 591 | 0.50 | 1.00 | 0.12 | 0.45 | 0.00/n/a (7) | 0.29/0.46 (129) | 0.15/0.11 (71) | 0 |
| Fearnleys | broker_monthly | 8 | 28 | 499 | 0.18 | 1.00 | 0.01 | 1.00 | 0.00/n/a (6) | 0.20/0.24 (46) | 0.52/0.40 (104) | 0 |
| The Signal Group | broker_weekly | 8 | 24 | 97 | 0.00 | 1.00 | 0.00 | n/a | n/a/n/a (0) | 0.43/0.30 (54) | 0.53/0.40 (68) | 0 |
| Baltic Exchange | broker_weekly | 8 | 0 | 64 | n/a | n/a | 0.00 | n/a | n/a/n/a (0) | n/a/0.00 (0) | 0.62/0.82 (16) | 0 |
| Breakwave Advisors | broker_daily | 8 | 0 | 65 | n/a | n/a | 0.00 | n/a | 0.00/n/a (3) | 0.35/0.53 (63) | 0.53/0.30 (51) | 0 |
| Fearnleys | broker_weekly | 8 | 0 | 8 | n/a | n/a | 0.00 | n/a | n/a/n/a (0) | 0.00/0.00 (3) | 0.58/0.53 (19) | 0 |
| Vale S.A. | sec_6k | 8 | 0 | 10 | n/a | n/a | 0.00 | n/a | 0.00/n/a (2) | 0.17/0.36 (24) | 0.29/0.16 (14) | 0 |
| Clarksons Hellas | broker_weekly | 8 | 0 | 102 | n/a | n/a | 0.00 | n/a | 0.08/0.50 (25) | 0.38/0.42 (16) | 0.38/0.38 (16) | 0 |
| Lion Shipbrokers | broker_weekly | 8 | 0 | 734 | n/a | n/a | 0.00 | n/a | 0.00/n/a (78) | 0.22/0.11 (9) | 0.64/0.56 (14) | 0 |
| Diana Shipping Inc. | sec_6k | 8 | 0 | 41 | n/a | n/a | 0.00 | n/a | 0.00/n/a (13) | 0.00/n/a (3) | 1.00/0.12 (5) | 0 |
| TORM plc | sec_6k | 8 | 0 | 1783 | n/a | n/a | 0.00 | n/a | 0.00/n/a (17) | 0.23/0.13 (35) | 0.50/0.10 (16) | 0 |
| Safe Bulkers, Inc. | sec_6k | 8 | 0 | 2421 | n/a | n/a | 0.00 | n/a | 0.00/n/a (67) | 0.21/0.10 (116) | 0.67/0.09 (61) | 0 |
| BHP Group Ltd | sec_6k | 8 | 0 | 8810 | n/a | n/a | 0.00 | n/a | 0.00/n/a (98) | 0.06/0.07 (287) | 0.32/0.12 (221) | 0 |
| Scorpio Tankers Inc. | sec_6k | 8 | 0 | 814 | n/a | n/a | 0.00 | n/a | 0.00/n/a (30) | 0.04/0.20 (27) | 0.67/0.07 (6) | 0 |
| Okeanis Eco Tankers Corp. | sec_6k | 8 | 0 | 1530 | n/a | n/a | 0.00 | n/a | 0.00/n/a (63) | 0.07/0.06 (14) | 0.75/0.02 (4) | 0 |
| Rio Tinto plc | sec_6k | 8 | 0 | 14857 | n/a | n/a | 0.00 | n/a | 0.00/n/a (60) | 0.10/0.07 (102) | 0.25/0.05 (60) | 0 |
| ISM Coasters & Mini-Bulkers | broker_weekly | 8 | 0 | 126 | n/a | n/a | 0.00 | n/a | n/a/n/a (0) | 0.31/0.29 (32) | 0.72/0.38 (61) | 0 |
| SFL Corporation Ltd | sec_6k | 8 | 0 | 1639 | n/a | n/a | 0.00 | n/a | 0.00/n/a (17) | 0.19/0.24 (42) | 0.38/0.06 (13) | 0 |
| Navigator Holdings Ltd. | sec_6k | 8 | 0 | 1871 | n/a | n/a | 0.00 | n/a | 0.01/1.00 (86) | 0.06/0.07 (70) | 0.48/0.08 (33) | 0 |
| DHT Holdings, Inc. | sec_6k | 8 | 0 | 1635 | n/a | n/a | 0.00 | n/a | 0.00/n/a (32) | 0.18/0.10 (22) | 0.36/0.05 (14) | 0 |
| Star Bulk Carriers Corp. | sec_6k | 8 | 0 | 2604 | n/a | n/a | 0.00 | n/a | 0.00/n/a (57) | 0.08/0.04 (36) | 0.46/0.05 (24) | 0 |
| Castor Maritime Inc. | sec_6k | 8 | 0 | 2179 | n/a | n/a | 0.00 | n/a | 0.00/n/a (49) | 0.00/0.00 (37) | 0.62/0.05 (8) | 0 |
| Dorian LPG Ltd. | sec_8k | 8 | 0 | 733 | n/a | n/a | 0.00 | n/a | 0.00/n/a (12) | 0.49/0.39 (55) | 0.54/0.14 (28) | 0 |
| International Seaways, Inc. | sec_8k | 8 | 0 | 1124 | n/a | n/a | 0.00 | n/a | 0.00/n/a (2) | 0.00/0.00 (3) | n/a/0.00 (0) | 0 |
| Seabrokers Chartering | broker_monthly | 8 | 0 | 2682 | n/a | n/a | 0.00 | n/a | 0.02/0.80 (379) | 0.04/0.31 (237) | 0.40/0.09 (62) | 0 |
| Ardmore Shipping Corp | sec_6k | 8 | 0 | 2868 | n/a | n/a | 0.00 | n/a | 0.00/n/a (36) | 0.32/0.20 (53) | 0.60/0.13 (30) | 0 |
| Seanergy Maritime Holdings Corp. | sec_6k | 8 | 0 | 1600 | n/a | n/a | 0.00 | n/a | 0.00/n/a (63) | 0.27/0.20 (41) | 0.60/0.07 (20) | 0 |
| EuroDry Ltd. | sec_6k | 8 | 0 | 1675 | n/a | n/a | 0.00 | n/a | 0.00/n/a (44) | 0.32/0.14 (19) | 0.47/0.10 (15) | 0 |
| Genco Shipping & Trading Ltd | sec_8k | 8 | 0 | 1702 | n/a | n/a | 0.00 | n/a | 0.00/n/a (1) | 0.00/0.00 (2) | n/a/0.00 (0) | 0 |
| Frontline plc | sec_6k | 7 | 0 | 3427 | n/a | n/a | 0.00 | n/a | 0.00/n/a (62) | 0.21/0.12 (52) | 0.62/0.08 (26) | 0 |
| Globus Maritime Ltd | sec_6k | 7 | 0 | 1763 | n/a | n/a | 0.00 | n/a | 0.00/n/a (28) | 0.00/0.00 (10) | 0.26/0.07 (19) | 0 |
| Teekay Tankers Ltd. | sec_6k | 6 | 0 | 3368 | n/a | n/a | 0.00 | n/a | 0.00/n/a (26) | 0.47/0.45 (87) | 0.67/0.17 (42) | 0 |
| Nordic American Tankers Ltd | sec_6k | 4 | 0 | 535 | n/a | n/a | 0.00 | n/a | 0.00/n/a (8) | 0.17/0.07 (6) | 0.25/0.16 (16) | 0 |
| Tsakos Energy Navigation Ltd | sec_6k | 4 | 0 | 1921 | n/a | n/a | 0.00 | n/a | 0.00/n/a (45) | 0.25/0.10 (24) | 0.56/0.08 (16) | 0 |
| **ALL** | | 412 | 33617 | 104319 | 0.99 | 0.83 | 0.23 | 0.71 | | | | 0 |

## Gate status (honest summary)

- **Numeric-observation recall >= 0.85: met overall (0.99 on text-supported gold) and for 18 of the 22 publishers that have CSV gold.** Not met: Drewry (0.60; its CSV gold is 98% chart history that is not printed in the markdown, the supported 2% are bullet values), GMS (0.50; the missing gold value is the issue volume "Volume 282", not market data), Fearnleys monthly (0.18) and The Signal Group (0.00): their gold values come from prose/figure-caption statements ("supply growth 4.7%", "Ballaster Count 191") that need phrase-level prose observation rules, not written yet.
- **Precision >= 0.95: NOT met against the CSV gold** (0.23 over all rule rows, 0.71 inside tables that have any gold). The CSV gold covers only the series CI builds, so most unmatched rule rows are real printed numbers that simply have no gold counterpart (e.g. Xclusiv, Gibson, Advanced publish many more columns than the CI series keeps). Where gold covers the table, precision is 0.91-1.00 for Agora, Alibra, Affinity, SSY, Poten, Breakwave, VesselsValue, MMi.
- **Fabrication: 0.** Every observation's printed cell is asserted verbatim in the chunk and its value re-derived from the printed text (`engine.verify_observation`); every prose record's printed numbers and event summary are asserted to be verbatim slices of the cited sentence (`engine.verify_prose`). `fab` column = rows dropped by those assertions during the eval (strict mode, a failure would have raised).
- **LLM-row recall (edge/event/claim) is informational and low** (edges 0.0-0.2, events ~0.3, claims ~0.5): the LLM chooses a small, subjective subset of sentences, the rules emit by pattern. Rule rows there are not gated.
