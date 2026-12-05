"""Fearnleys: rule-based extractor.

Report format: Weekly/monthly tanker, dry and gas reports; rate cards come from the Fearnpulse API, so prose dominates.
Tables become observations, 'Label: value' bullets become observations, number sentences become
claims/events, and S&P / charter / order / demolition sentences become edges (kb/extract_rules/engine.py,
prose_edges.py). Every row is tagged extractor="rules:fearnleys@<version>" and every printed number is asserted
verbatim in the source text.
"""
from .engine import Spec
from .prose_edges import EDGE_HOOKS

SPEC = Spec(name="fearnleys", version="1.0", prose_hooks=list(EDGE_HOOKS), dayfirst=True, edges=True)
