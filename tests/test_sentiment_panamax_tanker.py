"""A "Panamax" unit from a tanker report is an LR1 (clean/dirty products), not a
dry-bulk Panamax. `_fix_panamax` relabels it to MR/LR1, mirroring `_fix_handy`.

7 tanker sentences -> MR/LR1; 5 dry-bulk sentences -> stay Panamax.
Worldscale (WS) is a tanker-only unit, so a WS-quoted Panamax relabels.
"""
from scripts.sentiment.units import _fix_panamax


TANKER = [
    # Worldscale is tanker-only: a WS-quoted Panamax is a Panamax tanker, whatever desk filed it
    ("The market from Continent to the US Gulf has held steady at WS 147.5 basis 55,000 tonnes for panamax owners.", "baltic/dry"),
    ("Panamax Carib-to-USG rates continued the previous week's downward trend with rates around WS250.", "breakwave"),
    ("Status quo here as levels for 55,000 tonnes to the US Gulf have been holding steady at WS 132.5/135.", "baltic/tanker"),
    ("TD21 has slowly ticked upward this week as fixing has clipped units from the list at a reasonable pace.", "gibson"),
    ("The latest additions to OFAC's list grow the number of tankers sanctioned to 23 Panamax/LR1 and 15 Handies.", "breakwave"),
    ("Panamax tonne days in the Panamax tanker vessel size category for the clean cargo type continue to decrease.", "breakwave"),
    ("In first half of 2025, Panamax/LR1s rely on shadow refined products (clean and dirty) for 40% of their employment.", "breakwave"),
]

DRY = [
    ("Unsettling times for panamax operators with the BDI near historic lows and the BPI continuing to slide.", "baltic/dry"),
    ("A steady flow of Atlantic enquiry earlier this week did little to prevent falls in rates for transatlantic mineral cargoes.", "baltic/dry"),
    ("Spot rates for Capesizes rebounded on stronger iron ore demand.", "baltic/dry"),
    ("Red was the dominant colour across all Atlantic indexes, due to a lack of cargo supply in South America for the Panamax sector.", "banchero_costa"),
    ("The Panamax growth of tonne days declined this week, while a remarkable spike is recorded in the Supramax.", "breakwave"),
]


def test_tanker_panamax_units_relabel_to_mr_lr1():
    for text, desk in TANKER:
        assert _fix_panamax("Panamax", text, desk) == "MR/LR1", text


def test_dry_panamax_units_stay_panamax():
    for text, desk in DRY:
        assert _fix_panamax("Panamax", text, desk) == "Panamax", text


def test_other_segments_untouched():
    assert _fix_panamax("Capesize", "WS 25 for a TD21 cargo", "gibson") == "Capesize"
    assert _fix_panamax("MR/LR1", "Panamax tanker", "breakwave") == "MR/LR1"
