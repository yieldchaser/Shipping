"""Seasure Shipbroking (Blue Report): rule-based extractor.

Report format: Valuation tables (VesselsValue) and market prose.
Tables become observations, 'Label: value' bullets become observations, number sentences become
claims/events, and S&P / charter / order / demolition sentences become edges (kb/extract_rules/engine.py,
prose_edges.py). Every row is tagged extractor="rules:seasure@<version>" and every printed number is asserted
verbatim in the source text.
"""
from .engine import Spec
from .prose_edges import EDGE_HOOKS

SPEC = Spec(name="seasure", version="1.0", prose_hooks=list(EDGE_HOOKS), dayfirst=True,
            eu_row_re="TCE|TC routes|TC rates")
