"""AMD Token Lab decision-model client (task W12).

A small reusable client for the `/v1/systemone` structured-decision endpoint:

    POST https://api.tokenlab.amd.com/v1/systemone
    {"model": "d3" | "d3-flash" | "Clef",
     "state": "<text to judge>",
     "questions": {"<name>": {"type": "noul"|"choice"|"score", ...}}}

Response: `answers.<name>`:
  - noul   -> {"noul": p_yes, "probabilities": {"yes": p, "no": p}}       (Clef: no probabilities)
  - choice -> {"choice": str, "probabilities": {label: p}, "confidence": p}
  - score  -> {"score": float, "probabilities": {"0".."4": p}, "legend": {...}}

This module is deliberately UI-free: nothing here prints, logs or persists a key.
Keys are read at runtime from ~/.dsh/.credentials.yaml (refs.AMD_TOKENLAB_API_KEY_1..8).

Concurrency / budget rules enforced here:
  - 8 keys, per-key token bucket at 6 req/min (<= the server's 20/min cap, leaving
    room for the other workers who share the keys).
  - retries on 429/5xx with exponential backoff + jitter.
  - stop a key when its x-ratelimit-remaining-user-budget-usd header reads < 0.5.
  - sqlite disk cache under kb/state/_decide_cache/decide_cache.sqlite3 keyed by
    sha1(model + state + canonical questions); every successful call is cached so
    a crashed bulk run resumes for free.
"""
from __future__ import annotations

import hashlib
import json
import random
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

REPO = Path(__file__).resolve().parent.parent
CACHE_DIR = REPO / "kb" / "state" / "_decide_cache"
CACHE_DB = CACHE_DIR / "decide_cache.sqlite3"

DECIDE_URL = "https://api.tokenlab.amd.com/v1/systemone"
CHAT_URL = "https://api.tokenlab.amd.com/v1/chat/completions"

DECISION_MODELS = ("d3", "d3-flash", "Clef")
CHAT_MODELS = ("DeepSeek-V4-Flash", "DeepSeek-V4.1-Flash", "Gemma-4-31B-IT", "Qwen3.8-27B")

# Live keys after the 2026-12-04 revocation of _1.._7. _9/_10 are top-level
# entries (not under refs), _8 is in refs. key_pool() reads both locations.
KEY_NAMES = ["AMD_TOKENLAB_API_KEY_9", "AMD_TOKENLAB_API_KEY_10", "AMD_TOKENLAB_API_KEY_8"]
USER_AGENT = "shipping-kb/1.0"
BUDGET_FLOOR = 0.5            # stop a key when its remaining budget reads below this
MAX_RETRIES = 5
REQ_PER_MIN_PER_KEY = 6.0     # we keep <= 6/min/key; server caps at 20/min/key
BUCKET_CAPACITY = 6.0


def _credentials() -> dict:
    if yaml is None:
        return {}
    f = Path.home() / ".dsh" / ".credentials.yaml"
    if not f.exists():
        return {}
    try:
        return yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _key(name: str) -> str:
    cred = _credentials()
    # _9/_10 live at the top level; the older _1.._8 live under refs.
    return (cred.get(name) or (cred.get("refs") or {}).get(name) or "")


def key_pool() -> list[str]:
    """Configured AMD Token Lab keys (1..8), in order. Never expose values elsewhere."""
    return [_key(n) for n in KEY_NAMES if _key(n)]


# ---------------------------------------------------------------------------
# HTTP layer (swapped out by tests via monkeypatch)
# ---------------------------------------------------------------------------
def _post_json(url: str, payload: dict, headers: dict, timeout_s: float):
    """POST JSON; return (json_body_dict, response_headers_dict). Raises on HTTP error."""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        return body, {k.lower(): v for k, v in resp.headers.items()}


# ---------------------------------------------------------------------------
# Per-key token bucket
# ---------------------------------------------------------------------------
class KeyBucket:
    """Token bucket for one key. 6 tokens, refill 6/min. Skips when budget < floor."""

    def __init__(self, key: str, rate_per_min: float = REQ_PER_MIN_PER_KEY,
                 capacity: float = BUCKET_CAPACITY):
        self.key = key
        self.rate = rate_per_min / 60.0
        self.capacity = capacity
        self.tokens = capacity
        self.last = time.monotonic()
        self.budget: float | None = None        # last-seen remaining budget
        self.budget_seen = False                 # True once a response arrived
        self.lock = threading.Lock()
        self.requests = 0
        self.failures = 0
        self.first_budget: float | None = None   # for cost delta reporting

    def refill(self) -> None:
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
        self.last = now

    def try_take(self) -> bool:
        with self.lock:
            self.refill()
            # Only an *observed* budget below the floor counts as exhausted. A key
            # that never reports a budget header (None) is treated as usable.
            if self.budget_seen and self.budget is not None and self.budget < BUDGET_FLOOR:
                return False
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                self.requests += 1
                return True
            return False

    def note_success(self, budget: str | None) -> None:
        with self.lock:
            self.budget_seen = True
            if budget is not None:
                try:
                    self.budget = float(budget)
                except ValueError:
                    pass
                if self.first_budget is None:
                    self.first_budget = self.budget

    def note_failure(self) -> None:
        with self.lock:
            self.failures += 1


class KeyPool:
    """All configured keys; thread-safe acquire that blocks until a token is free."""

    def __init__(self, key_names: list[str] | None = None):
        keys = [_key(k) for k in (key_names or KEY_NAMES)]
        keys = [k for k in keys if k]
        self.buckets = [KeyBucket(k) for k in keys]
        self.cond = threading.Condition()
        self.started = time.monotonic()
        self.last_budget: dict[str, float] = {}  # key last4 -> budget

    @property
    def n_keys(self) -> int:
        return len(self.buckets)

    def acquire(self, timeout_s: float = 60.0) -> KeyBucket | None:
        deadline = time.monotonic() + timeout_s
        with self.cond:
            while True:
                for b in self.buckets:
                    if b.try_take():
                        return b
                # Fail fast once every key is budget-exhausted (no point waiting).
                if self.n_keys and all(
                    b.budget_seen and b.budget is not None and b.budget < BUDGET_FLOOR
                    for b in self.buckets
                ):
                    return None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self.cond.wait(timeout=min(remaining, 1.0))

    def note_success(self, bucket: KeyBucket, budget: str | None) -> None:
        bucket.note_success(budget)
        if budget is not None:
            self.last_budget[bucket.key[-4:]] = float(budget)

    def exhausted_buckets(self) -> int:
        return sum(1 for b in self.buckets
                   if b.budget_seen and b.budget is not None and b.budget < BUDGET_FLOOR)

    def budget_delta(self) -> float:
        """Sum over keys of (first_seen_budget - last_seen_budget). Shared keys make
        this an upper bound on this process's spend, but it is the only cost signal
        the systemone endpoint exposes."""
        total = 0.0
        for b in self.buckets:
            if b.budget_seen and b.first_budget is not None and b.budget is not None:
                total += max(0.0, b.first_budget - b.budget)
        return total

    def stats(self) -> dict:
        return {
            "n_keys": self.n_keys,
            "requests": sum(b.requests for b in self.buckets),
            "failures": sum(b.failures for b in self.buckets),
            "exhausted": self.exhausted_buckets(),
            "budget_delta": round(self.budget_delta(), 6),
            "elapsed_s": round(time.monotonic() - self.started, 1),
        }


# ---------------------------------------------------------------------------
# sqlite disk cache
# ---------------------------------------------------------------------------
class DecideCache:
    def __init__(self, db: Path = CACHE_DB):
        db.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db), check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS decide_cache ("
            " cache_key TEXT PRIMARY KEY,"
            " model TEXT, state TEXT, questions_json TEXT,"
            " answers_json TEXT, budget TEXT, latency_s REAL, created_at TEXT)"
        )
        self.conn.commit()
        self.lock = threading.Lock()

    def get(self, cache_key: str) -> dict | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT answers_json FROM decide_cache WHERE cache_key=?",
                (cache_key,),
            ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row[0])
        except Exception:
            return None

    def put(self, cache_key: str, model: str, state: str, questions: dict,
            answers: dict, budget: str | None, latency_s: float) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO decide_cache (cache_key, model, state,"
                " questions_json, answers_json, budget, latency_s, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (cache_key, model, state, json.dumps(questions, sort_keys=True,
                                                     ensure_ascii=False),
                 json.dumps(answers, ensure_ascii=False), budget, latency_s,
                 time.strftime("%Y-%m-%d %H:%M:%S")),
            )
            self.conn.commit()

    def count(self) -> int:
        with self.lock:
            row = self.conn.execute("SELECT COUNT(*) FROM decide_cache").fetchone()
        return int(row[0]) if row else 0

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass


_pool = KeyPool()
_cache: DecideCache | None = None
_cache_lock = threading.Lock()


def _get_cache() -> DecideCache:
    global _cache
    with _cache_lock:
        if _cache is None:
            _cache = DecideCache()
        return _cache


def cache_size() -> int:
    return _get_cache().count()


def reset_cache_for_tests(db: Path | None = None) -> None:
    """Point the module cache at a fresh (test) sqlite file and reset the key pool."""
    global _cache
    with _cache_lock:
        if _cache is not None:
            _cache.close()
        _cache = DecideCache(db) if db is not None else None


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------
class DecisionError(RuntimeError):
    pass


class BudgetError(RuntimeError):
    pass


def canonical_questions(questions: dict) -> str:
    return json.dumps(questions, sort_keys=True, ensure_ascii=False)


def cache_key(model: str, state: str, questions: dict) -> str:
    payload = f"{model}\x1f{state}\x1f{canonical_questions(questions)}"
    return hashlib.sha1(payload.encode("utf-8", "replace")).hexdigest()


def _backoff_seconds(attempt: int, retry_after: str | None = None) -> float:
    if retry_after is not None:
        try:
            return float(retry_after) + random.uniform(0.1, 0.5)
        except ValueError:
            pass
    return min(2 ** attempt, 30.0) + random.uniform(0.1, 0.6)


def _request_once(bucket: KeyBucket, body: dict, timeout_s: float) -> dict:
    """One HTTP attempt; returns {ok, data, budget, http, error, retry_after}."""
    headers = {
        "Authorization": f"Bearer {bucket.key}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    try:
        data, resp_headers = _post_json(DECIDE_URL, body, headers, timeout_s)
        budget = resp_headers.get("x-ratelimit-remaining-user-budget-usd")
        _pool.note_success(bucket, budget)
        return {"ok": True, "data": data, "budget": budget}
    except urllib.error.HTTPError as e:
        bucket.note_failure()
        ra = None
        if e.headers is not None:
            ra = e.headers.get("Retry-After")
        return {"ok": False, "http": e.code, "retry_after": ra, "error": f"http_{e.code}"}
    except Exception as e:
        bucket.note_failure()
        return {"ok": False, "http": None, "retry_after": None,
                "error": f"{type(e).__name__}: {str(e)[:120]}"}


def decide(state: str, questions: dict, model: str = "d3", timeout_s: float = 120.0,
           use_cache: bool = True) -> dict:
    """Ask one structured decision; returns the `answers` dict.

    Raises DecisionError (HTTP/retries), BudgetError (all keys exhausted), or
    ValueError for an unknown model.
    """
    if model not in DECISION_MODELS:
        raise ValueError(f"systemone does not serve chat model {model!r}; use decide() "
                         "with d3/d3-flash/Clef or chat_tone() for chat models")
    ck = cache_key(model, state, questions)
    if use_cache:
        cached = _get_cache().get(ck)
        if cached is not None:
            return cached

    body = {"model": model, "state": state, "questions": questions}
    last_error = None
    latency = None
    for attempt in range(MAX_RETRIES):
        bucket = _pool.acquire(timeout_s=90.0)
        if bucket is None:
            ex = _pool.exhausted_buckets()
            if ex == _pool.n_keys and _pool.n_keys > 0:
                raise BudgetError(f"all {ex} AMD keys exhausted (budget < {BUDGET_FLOOR})")
            raise BudgetError("no AMD key available within 90s (rate limited)")
        t0 = time.monotonic()
        res = _request_once(bucket, body, timeout_s)
        if res["ok"]:
            latency = time.monotonic() - t0
            answers = res["data"].get("answers") if isinstance(res["data"], dict) else None
            if not isinstance(answers, dict):
                raise DecisionError(f"unexpected systemone response: {json.dumps(res['data'])[:300]}")
            if use_cache:
                _get_cache().put(ck, model, state, questions, answers,
                                 res.get("budget"), latency)
            _set_last_latency(latency)
            return answers
        code = res.get("http")
        if code in (429,) or (code is not None and code >= 500):
            time.sleep(_backoff_seconds(attempt, res.get("retry_after")))
            last_error = res.get("error")
            continue
        # 4xx other than 429 is not retryable
        raise DecisionError(res.get("error") or f"http_{code}")
    raise DecisionError(f"retries exhausted: {last_error}")


# Thread-local so decide_many can report the HTTP-call latency of each item.
_LAST_LATENCY = threading.local()


def _set_last_latency(latency: float | None) -> None:
    _LAST_LATENCY.value = latency


def last_latency() -> float | None:
    return getattr(_LAST_LATENCY, "value", None)


def decide_many(items: list[dict], questions: dict, model: str = "d3",
                workers: int = 4, timeout_s: float = 120.0,
                use_cache: bool = True):
    """Score many states with a thread pool; yields result dicts as they finish.

    `items` is a list of dicts, each needing a `state` (or `text`) key and
    optionally `text_hash` / `index`. Every cached item is emitted first, then
    the remaining items are worked through `workers` concurrent threads. Results:

      {"index": i, "text_hash": h, "cached": bool,
       "answers": dict | None, "error": str | None}

    Resumable: an item whose cache key already exists in the sqlite cache is
    served from cache and no API call is made.
    """
    pending: list[tuple[int, dict, str, str]] = []
    for i, item in enumerate(items):
        state = item.get("state")
        if not state:
            state = item.get("text", "")
        h = item.get("text_hash") or cache_key(model, state, questions)
        ck = cache_key(model, state, questions)
        if use_cache:
            cached = _get_cache().get(ck)
            if cached is not None:
                yield {"index": item.get("index", i), "text_hash": h, "cached": True,
                       "answers": cached, "error": None}
                continue
        pending.append((i, item, state, ck))
    if not pending:
        return

    from concurrent.futures import ThreadPoolExecutor, as_completed

    with ThreadPoolExecutor(max_workers=workers) as ex:
        future_map = {}
        for (i, item, state, ck) in pending:
            fut = ex.submit(decide, state, questions, model, timeout_s, use_cache)
            future_map[fut] = (i, item, ck)
        for fut in as_completed(future_map):
            i, item, ck = future_map[fut]
            try:
                answers = fut.result()
                lat = getattr(_LAST_LATENCY, "v", 0.0)
                yield {"index": item.get("index", i), "text_hash": item.get("text_hash"),
                       "cached": False, "answers": answers, "error": None,
                       "latency": lat}
            except Exception as e:
                yield {"index": item.get("index", i), "text_hash": item.get("text_hash"),
                       "cached": False, "answers": None,
                       "error": f"{type(e).__name__}: {e}",
                       "latency": getattr(_LAST_LATENCY, "v", 0.0)}


# ---------------------------------------------------------------------------
# Chat-model tone (used by the benchmark and QA, not by bulk scoring)
# ---------------------------------------------------------------------------
CHAT_SYSTEM = (
    "You are a freight-market analyst. Read the shipbroker commentary and judge "
    "the tone of the FREIGHT/EARNINGS outlook for the stated segment. "
    "Respond with one JSON object only: "
    "{\"tone\": \"bullish\"|\"neutral\"|\"bearish\"}. "
    "bullish = rates rising/firming or expected to improve; bearish = rates "
    "falling/softening or expected to weaken; neutral = steady, balanced, mixed "
    "or no directional view. Market reporting of falling rates counts as bearish; "
    "a forward-looking view takes precedence over the current quote."
)

CHAT_USER = "Segment: {segment}. Issue date: {issue_date}. Commentary:\n{text}"


def chat_tone(state: str, segment: str = "", issue_date: str = "",
              model: str = "DeepSeek-V4-Flash", timeout_s: float = 180.0,
              keys: list[str] | None = None) -> dict:
    """One strict-JSON chat call returning {"tone": label}. Uses a rotating key
    pool over ALL configured keys (chat shares the 20/min/key cap)."""
    messages = [
        {"role": "system", "content": CHAT_SYSTEM},
        {"role": "user", "content": CHAT_USER.format(segment=segment,
                                                     issue_date=issue_date, text=state)},
    ]
    body = {"model": model, "messages": messages, "max_tokens": 80,
            "temperature": 0.0, "stream": False}
    keys = keys or key_pool()
    if not keys:
        raise BudgetError("no AMD chat keys configured")
    last = None
    for attempt in range(MAX_RETRIES):
        k = keys[attempt % len(keys)]
        headers = {"Authorization": f"Bearer {k}", "Content-Type": "application/json",
                   "User-Agent": USER_AGENT}
        try:
            data, _h = _post_json(CHAT_URL, body, headers, timeout_s)
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
            tone = _parse_chat_tone(content)
            return {"tone": tone, "raw": content, "model": model, "ok": True}
        except urllib.error.HTTPError as e:
            code = e.code
            if code in (429,) or code >= 500:
                time.sleep(_backoff_seconds(attempt))
                last = f"http_{code}"
                continue
            raise DecisionError(f"chat http_{code}")
        except Exception as e:
            time.sleep(_backoff_seconds(attempt))
            last = f"{type(e).__name__}: {str(e)[:100]}"
    raise DecisionError(f"chat retries exhausted: {last}")


def _parse_chat_tone(content: str) -> str:
    import re
    m = re.search(r"\{[\s\S]*\}", content)
    if not m:
        raise DecisionError(f"no JSON in chat reply: {content[:160]}")
    try:
        obj = json.loads(m.group(0))
    except Exception:
        raise DecisionError(f"bad JSON in chat reply: {content[:160]}")
    tone = str(obj.get("tone", "")).strip().lower()
    if tone not in ("bullish", "neutral", "bearish"):
        raise DecisionError(f"bad tone {tone!r} in chat reply: {content[:160]}")
    return tone


if __name__ == "__main__":  # pragma: no cover - smoke test
    print("key pool size:", _pool.n_keys)
    print("cache rows:", _get_cache().count())
    if _pool.n_keys:
        a = decide("The Capesize market saw another positive week as the BCI 5TC "
                   "gained slightly to $28,000 per day.",
                   {"tone": {"type": "choice",
                             "criteria": {"bullish": "rising", "neutral": "steady",
                                          "bearish": "falling"}}},
                   model="d3-flash")
        print("tone answer:", json.dumps(a)[:300])
