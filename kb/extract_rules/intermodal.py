"""Intermodal Shipbrokers: rule-based extractor.

Report format: Weekly report: Baltic indices, TC rates, bunkers, FX, macro, newbuilding / demolition price tables with dd/mm/yyyy column dates; S&P and fixture prose.
Tables become observations, 'Label: value' bullets become observations, number sentences become
claims/events, and S&P / charter / order / demolition sentences become edges (kb/extract_rules/engine.py,
prose_edges.py). Every row is tagged extractor="rules:intermodal@<version>" and every printed number is asserted
verbatim in the source text.
"""
from .engine import Spec
from .prose_edges import EDGE_HOOKS

SPEC = Spec(name="intermodal", version="1.0", prose_hooks=list(EDGE_HOOKS), dayfirst=True)
