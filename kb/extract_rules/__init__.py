"""W16: deterministic (no-LLM) extraction for the weekly KB ingest.

    from extract_rules import extract_doc
    out = extract_doc(doc, chunks, linker)      # {"observations", "gated", "stats", "extractor"}

`doc`   : {doc_id, publisher_id, doc_type, published_at, title}
`chunks`: [{chunk_id, ord, kind ('prose'|'table'), body, sentences [(sid, start, end)], heading_path, extract}]

Dispatch is by publisher_id (see `PUBLISHERS`); unknown publishers get the generic fallback (tables +
number sentences), so nothing is silently dropped. Every row is tagged `extractor="rules:<name>@<version>"`.
"""
from __future__ import annotations

import importlib
import re

from .engine import ENGINE_VERSION, FabricationError, Spec, run  # noqa: F401

# (regex on publisher_id, module name) -- first match wins
PUBLISHERS: list[tuple[str, str]] = []
_CACHE: dict[str, object] = {}


def _register(pattern: str, module: str) -> None:
    PUBLISHERS.append((pattern, module))


def spec_for(publisher_id: str | None, doc_type: str | None = None) -> Spec:
    pid = publisher_id or ""
    if str(doc_type or "").startswith("sec_"):
        if "sec_issuers" not in _CACHE:
            _CACHE["sec_issuers"] = importlib.import_module(f"{__name__}.sec_issuers")
        return _CACHE["sec_issuers"].SPEC
    for pattern, module in PUBLISHERS:
        if re.search(pattern, pid, re.I):
            if module not in _CACHE:
                _CACHE[module] = importlib.import_module(f"{__name__}.{module}")
            return _CACHE[module].SPEC
    from .generic import SPEC
    return SPEC


def extract_doc(doc: dict, chunks: list[dict], linker=None, strict: bool = True) -> dict:
    spec = spec_for(doc.get("publisher_id"), doc.get("doc_type"))
    mod = _CACHE.get(spec.name)
    runner = getattr(mod, "extract", None) if mod else None
    if runner is not None:
        return runner(spec, doc, chunks, linker, strict)
    return run(spec, doc, chunks, linker, strict)


from . import registry  # noqa: E402,F401  (populates PUBLISHERS)
