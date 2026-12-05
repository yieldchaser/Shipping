"""VesselsValue (via Hellenic Shipping News): rule-based extractor.

Report format: Value matrix by vessel class and age with '+0.2% (320k)' cells; weekly sale table with price and VV value.
Tables become observations, 'Label: value' bullets become observations, number sentences become
claims/events, and S&P / charter / order / demolition sentences become edges (kb/extract_rules/engine.py,
prose_edges.py). Every row is tagged extractor="rules:vesselsvalue@<version>" and every printed number is asserted
verbatim in the source text.
"""
from .engine import Spec
from .prose_edges import EDGE_HOOKS

SPEC = Spec(name="vesselsvalue", version="1.0", prose_hooks=list(EDGE_HOOKS), dayfirst=True)
