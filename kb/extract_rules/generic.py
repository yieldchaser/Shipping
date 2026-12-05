"""Generic fallback: tables -> observations, number sentences -> claims/events (unknown publishers)."""
from .engine import Spec
from .prose_edges import EDGE_HOOKS

SPEC = Spec(name="generic", version="1.0", num_conv="auto", prose_hooks=list(EDGE_HOOKS))
