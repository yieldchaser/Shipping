"""SSY (Simpson Spence Young): rule-based extractor.

Report format: Weekly dry bulk / tanker route tables and market prose.
Tables become observations, 'Label: value' bullets become observations, number sentences become
claims/events, and S&P / charter / order / demolition sentences become edges (kb/extract_rules/engine.py,
prose_edges.py). Every row is tagged extractor="rules:ssy@<version>" and every printed number is asserted
verbatim in the source text.
"""
from .engine import Spec
from .prose_edges import EDGE_HOOKS

SPEC = Spec(name="ssy", version="1.0", prose_hooks=list(EDGE_HOOKS), dayfirst=True)
