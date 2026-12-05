"""GMS Inc.: rule-based extractor.

Report format: Weekly demolition market report: reported sales (vessel, ldt, price) and price-range tables with mm/dd/yyyy dates.
Tables become observations, 'Label: value' bullets become observations, number sentences become
claims/events, and S&P / charter / order / demolition sentences become edges (kb/extract_rules/engine.py,
prose_edges.py). Every row is tagged extractor="rules:gms@<version>" and every printed number is asserted
verbatim in the source text.
"""
from .engine import Spec
from .prose_edges import EDGE_HOOKS

SPEC = Spec(name="gms", version="1.0", prose_hooks=list(EDGE_HOOKS), dayfirst=False)
