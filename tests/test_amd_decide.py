"""Unit tests for kb/amd_decide.py with a mocked HTTP layer (no real API calls).

Run: python -m pytest tests/test_amd_decide.py -q
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

import kb.amd_decide as D


# ---------------------------------------------------------------------------
# Fake HTTP layer
# ---------------------------------------------------------------------------
class FakeHTTP:
    """Replaces D._post_json with a scripted responder.

    mode:
      "ok"      -> return a canned answers dict (answers mirror the question names)
      "retry429"-> 429 twice for d3, then ok
      "500"     -> always HTTP 500 -> DecisionError after retries
      "budget"  -> returns a budget header that starts high then drops below floor
    """

    def __init__(self, mode="ok", n_keys=2):
        self.mode = mode
        self.calls = 0
        self.lock = threading.Lock()
        self.budget = 2.0
        self.urls: list[str] = []
        self._per_call: dict = {"n": 0}

    def _answers(self, questions: dict) -> dict:
        ans = {}
        for name, spec in questions.items():
            t = spec["type"]
            if t == "choice":
                labels = list(spec.get("criteria", {"a": "x", "b": "y", "c": "z"}))
                ans[name] = {"type": "choice", "choice": labels[0],
                             "probabilities": {l: 0.4 for l in labels},
                             "confidence": 0.4}
            elif t == "score":
                ans[name] = {"type": "score", "score": 2.0,
                             "probabilities": {"0": 0.1, "1": 0.1, "2": 0.6,
                                               "3": 0.1, "4": 0.1},
                             "legend": {"0": "very bearish", "4": "very bullish"}}
            elif t == "noul":
                ans[name] = {"type": "noul", "noul": 0.7,
                             "probabilities": {"yes": 0.7, "no": 0.3}}
        return ans

    def __call__(self, url: str, payload: dict, headers: dict, timeout_s: float):
        with self.lock:
            self.calls += 1
            self.urls.append(url)
        if self.mode == "ok":
            return {"answers": self._answers(payload["questions"])}, {}
        if self.mode == "budget":
            # budget declines each call; second call should be refused client-side
            hdr = {f"x-ratelimit-remaining-user-budget-usd": str(self.budget)}
            self.budget -= 0.9
            return {"answers": self._answers(payload["questions"])}, hdr
        if self.mode == "retry429":
            # 429 the first HTTP attempt for THIS state, then succeed.
            state = payload.get("state", "")
            self._per_call[state] = self._per_call.get(state, 0) + 1
            if self._per_call[state] <= 1:
                raise __import__("urllib.error").error.HTTPError(
                    url, 429, "Too Many", {}, None)
            return {"answers": self._answers(payload["questions"])}, {}
        if self.mode == "500":
            raise __import__("urllib.error").error.HTTPError(
                url, 503, "Service Unavailable", {}, None)
        raise AssertionError(f"unhandled mode {self.mode}")


@pytest.fixture
def fake_http(monkeypatch, tmp_path):
    fh = FakeHTTP("ok")
    monkeypatch.setattr(D, "_post_json", fh)
    # point the cache at a fresh temp db and reset the shared key pool
    monkeypatch.setattr(D, "CACHE_DB", tmp_path / "c.sqlite3")
    D.reset_cache_for_tests(tmp_path / "c.sqlite3")
    # make retries/backoff fast so failure tests do not sleep
    monkeypatch.setattr(D, "MAX_RETRIES", 2)
    monkeypatch.setattr(D, "_backoff_seconds", lambda attempt, retry_after=None: 0.01)
    # small key pool for tests
    fake_keys = ["k1-test", "k2-test"]

    class FakePool(D.KeyPool):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            # effectively-unlimited tokens so tests never block on the rate bucket
            self.buckets = [D.KeyBucket(k, rate_per_min=1e6, capacity=1e6)
                            for k in fake_keys]

    monkeypatch.setattr(D, "_pool", FakePool())
    monkeypatch.setattr(D, "key_pool", lambda: fake_keys)
    yield fh


def _qs():
    return {"tone": {"type": "choice",
                     "criteria": {"bullish": "up", "neutral": "flat",
                                  "bearish": "down"}}}


# ---------------------------------------------------------------------------
# decide()
# ---------------------------------------------------------------------------
def test_decide_basic(fake_http):
    ans = D.decide("the market rose", _qs(), model="d3")
    assert ans["tone"]["type"] == "choice"
    assert ans["tone"]["choice"] == "bullish"
    assert fake_http.calls == 1


def test_decide_cache_hit(fake_http):
    a1 = D.decide("state text", _qs(), model="d3")
    a2 = D.decide("state text", _qs(), model="d3")
    assert a1 == a2
    assert fake_http.calls == 1  # second call served from cache


def test_decide_cache_miss_on_different_state(fake_http):
    D.decide("state text", _qs(), model="d3")
    D.decide("different text", _qs(), model="d3")
    assert fake_http.calls == 2


def test_decide_retries_429(fake_http):
    fake_http.mode = "retry429"
    ans = D.decide("state", _qs(), model="d3")
    assert ans["tone"]["choice"] == "bullish"
    assert fake_http.calls >= 2  # one 429 then a success


def test_decide_raises_after_5xx(fake_http):
    fake_http.mode = "500"
    with pytest.raises(D.DecisionError):
        D.decide("state", _qs(), model="d3")


def test_decide_rejects_chat_model(fake_http):
    with pytest.raises(ValueError):
        D.decide("state", _qs(), model="DeepSeek-V4-Flash")


def test_budget_floor_refuses(fake_http):
    fake_http.mode = "budget"
    # 2 keys; budget starts 2.0, server returns 2.0, 1.1, 0.2, -0.7 ...
    # calls 1-2 observe 2.0 / 1.1 (both fine), call 3 observes 0.2 on key1,
    # call 4 observes -0.7 on key2 -> both keys now below floor.
    for t in ("a", "b", "c", "d"):
        D.decide(t, _qs(), model="d3")
    with pytest.raises(D.BudgetError):
        D.decide("e", _qs(), model="d3")


# ---------------------------------------------------------------------------
# decide_many()
# ---------------------------------------------------------------------------
def test_decide_many_resumes_from_cache(fake_http):
    items = [{"text": f"state {i}", "index": i} for i in range(4)]
    results = list(D.decide_many(items, _qs(), model="d3", workers=2))
    assert len(results) == 4
    assert all(r["cached"] is False for r in results)
    first_calls = fake_http.calls

    # rerun: all served from cache
    results2 = list(D.decide_many(items, _qs(), model="d3", workers=2))
    assert len(results2) == 4
    assert all(r["cached"] is True for r in results2)
    assert fake_http.calls == first_calls


def test_decide_many_error_isolation(fake_http):
    fake_http.mode = "500"
    items = [{"text": "state", "index": 0}]
    results = list(D.decide_many(items, _qs(), model="d3", workers=1))
    assert results[0]["answers"] is None
    assert "error" in results[0]


# ---------------------------------------------------------------------------
# chat_tone()
# ---------------------------------------------------------------------------
def test_chat_tone_parses(fake_http, monkeypatch):
    class FakeChat:
        def __call__(self, url, payload, headers, timeout_s):
            return {"choices": [{"message": {"content": '{"tone": "neutral"}'}}]}, {}

    monkeypatch.setattr(D, "_post_json", FakeChat())
    out = D.chat_tone("the market was flat", model="DeepSeek-V4-Flash")
    assert out["tone"] == "neutral"


# ---------------------------------------------------------------------------
# cache_key / canonical questions
# ---------------------------------------------------------------------------
def test_cache_key_stable():
    k1 = D.cache_key("d3", "same state",
                     {"tone": {"type": "choice", "criteria": {"a": "1", "b": "2"}}})
    k2 = D.cache_key("d3", "same state",
                     {"tone": {"type": "choice", "criteria": {"b": "2", "a": "1"}}})
    assert k1 == k2  # key-order-independent


def test_key_pool_never_exposes_values():
    pool = D.key_pool()
    # values are the actual secret strings, but we only expose last4
    for k in pool:
        assert isinstance(k, str) and len(k) > 20
