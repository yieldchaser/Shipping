"""Banchero Costa: rule-based extractor.

Report format: Weekly: freight/FFA/commodity/bunker tables with d-Mon column dates, S&P and fixture prose.
Tables become observations, 'Label: value' bullets become observations, number sentences become
claims/events, and S&P / charter / order / demolition sentences become edges (kb/extract_rules/engine.py,
prose_edges.py). Every row is tagged extractor="rules:banchero@<version>" and every printed number is asserted
verbatim in the source text.
"""
from .engine import Spec
from .prose_edges import EDGE_HOOKS

SPEC = Spec(name="banchero", version="1.0", prose_hooks=list(EDGE_HOOKS), dayfirst=True)
