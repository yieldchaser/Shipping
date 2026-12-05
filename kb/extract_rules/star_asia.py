"""Star Asia Shipbroking: rule-based extractor.

Report format: Weekly: index, demolition, scrap, FX, metals tables; cells like 'WoW: +0.28%'.
Tables become observations, 'Label: value' bullets become observations, number sentences become
claims/events, and S&P / charter / order / demolition sentences become edges (kb/extract_rules/engine.py,
prose_edges.py). Every row is tagged extractor="rules:star_asia@<version>" and every printed number is asserted
verbatim in the source text.
"""
from .engine import Spec
from .prose_edges import EDGE_HOOKS

SPEC = Spec(name="star_asia", version="1.0", prose_hooks=list(EDGE_HOOKS), dayfirst=True)
