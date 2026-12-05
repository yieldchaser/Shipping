"""SEC issuers (6-K, 10-Q, 8-K): rule-based extractor.

Report format: Company filings: financial tables (US convention, mm/dd/yyyy) and results prose; dispatched by doc_type sec_*.
Tables become observations, 'Label: value' bullets become observations, number sentences become
claims/events, and S&P / charter / order / demolition sentences become edges (kb/extract_rules/engine.py,
prose_edges.py). Every row is tagged extractor="rules:sec_issuers@<version>" and every printed number is asserted
verbatim in the source text.
"""
from .engine import Spec
from .prose_edges import EDGE_HOOKS

SPEC = Spec(name="sec_issuers", version="1.0", prose_hooks=list(EDGE_HOOKS), dayfirst=False)
