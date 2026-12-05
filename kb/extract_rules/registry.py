"""Publisher -> module registry (first regex match on publisher_id wins)."""
from . import _register

for _pat, _mod in [
    (r"Metals Market Index|\bMMi\b", "mmi"),
    (r"^Intermodal", "intermodal"),
    (r"^Drewry", "drewry"),
    (r"^Banchero", "banchero"),
    (r"^Star Asia", "star_asia"),
    (r"^VesselsValue", "vesselsvalue"),
    (r"^Xclusiv", "xclusiv"),
    (r"^Advanced Shipping", "advanced"),
    (r"^Agora", "agora"),
    (r"^SSY|Simpson Spence", "ssy"),
    (r"^Gibson", "gibson"),
    (r"^Seasure", "seasure"),
    (r"Shanghai Metals Market|\bSMM\b", "smm"),
    (r"^Alibra", "alibra"),
    (r"^Affinity", "affinity"),
    (r"^Athenian", "athenian"),
    (r"^Best Oasis", "best_oasis"),
    (r"^Baltic Exchange", "baltic"),
    (r"^Breakwave", "breakwave"),
    (r"^GMS", "gms"),
    (r"^Poten", "poten"),
    (r"^Fearnley", "fearnleys"),
    (r"^The Signal Group|^Signal", "signal"),
    (r"^Lion", "lion"),
    (r"^ISM", "ism_coasters"),
    (r"^Clarksons", "clarksons_hellas"),
    (r"^Seabrokers", "seabrokers"),
]:
    _register(_pat, _mod)
