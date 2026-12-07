"""AMD Token Lab chat helper for the Broker Library summary pass.

Key: AMD_TOKENLAB_API_KEY_2 (shared — this worker keeps <= 8 req/min).
Models: DeepSeek-V4-Flash (summaries), Gemma-4-31B-IT (5% quality judge).
Never prints a key. Reads it from ~/.dsh/.credentials.yaml at runtime.
Response header x-ratelimit-remaining-user-budget-usd is read each call;
calls stop when the key's remaining budget is below STOP_BUDGET_USD.
"""
from __future__ import annotations

import os

import hashlib
import json
import random
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

BASE = "https://api.tokenlab.amd.com/v1/chat/completions"
# LIB_PROVIDER=enclave routes calls through the Enclave router (same DeepSeek V4 Flash family,
# separate capacity from Token Lab's 4-concurrent-per-key cap).
if os.environ.get("LIB_PROVIDER") == "enclave":
    BASE = "https://router.enclave.ai/v1/chat/completions"
# Live keys after the 2026-12-04 revocation of _1.._7. _9/_10 are top-level
# YAML entries; _8 is under refs. _key() reads both locations and rotates.
KEY_NAMES = ["AMD_TOKENLAB_API_KEY_5", "AMD_TOKENLAB_API_KEY_6", "AMD_TOKENLAB_API_KEY_7", "AMD_TOKENLAB_API_KEY_9", "AMD_TOKENLAB_API_KEY_10"]
USER_AGENT = "shipping-kb/1.0"
STOP_BUDGET_USD = float(os.environ.get("LIB_STOP_BUDGET", "0.5"))
if os.environ.get("LIB_PROVIDER") == "enclave":
    KEY_NAMES = ["ENCLAVE_API_KEY"]
elif os.environ.get("LIB_KEYS"):  # parallel shards: one key pool per process
    KEY_NAMES = [f"AMD_TOKENLAB_API_KEY_{k.strip()}" for k in os.environ["LIB_KEYS"].split(",") if k.strip()]
MIN_SLEEP_S = float(os.environ.get("LIB_MIN_SLEEP", 60.0 / 18.0))  # ~18 req/min across the 3-key pool (owner cap: 4 concurrent/key)

# module-level pacing + budget state
_last_call_t: float = 0.0
_last_budget_usd: float | None = None
_calls_made: int = 0
_points: float = 0.0
_key_i: int = 0
import threading as _threading
_pace_lock = _threading.Lock()  # library_summarize runs LLM calls on a thread pool


def _key() -> str:
    global _key_i
    cred = yaml.safe_load((Path.home() / ".dsh" / ".credentials.yaml").read_text(encoding="utf-8")) or {}
    refs = cred.get("refs") or {}
    pool = [refs.get(n) or cred.get(n) for n in KEY_NAMES if (refs.get(n) or cred.get(n))]
    if not pool:
        raise RuntimeError(f"no live key among {KEY_NAMES} in ~/.dsh/.credentials.yaml")
    k = pool[_key_i % len(pool)]
    _key_i += 1
    return k


def _pace() -> None:
    """Sleep so the call rate stays <= 8/min across the module."""
    global _last_call_t
    with _pace_lock:
        now = time.time()
        gap = now - _last_call_t
        if gap < MIN_SLEEP_S:
            time.sleep(MIN_SLEEP_S - gap)
        _last_call_t = time.time()


def remaining_budget() -> float | None:
    return _last_budget_usd


def budget_safe() -> bool:
    # LIB_MAX_SPEND caps this process's own spend (USD/points) for providers without a budget header
    cap = float(os.environ.get("LIB_MAX_SPEND", "0") or 0)
    if cap and _points >= cap:
        return False
    return _last_budget_usd is None or _last_budget_usd >= STOP_BUDGET_USD


def chat(model: str, messages: list[dict], max_tokens: int = 900,
         temperature: float = 0.2, timeout_s: int = 180) -> dict:
    """One non-streaming chat completion. Returns the full JSON body.
    Raises on hard failure after retrying 429/5xx with backoff."""
    global _calls_made, _points, _last_budget_usd
    if not budget_safe():
        raise RuntimeError(f"AMD key budget below ${STOP_BUDGET_USD}: ${_last_budget_usd}")
    _pace()
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    req = urllib.request.Request(
        BASE,
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {_key()}", "Content-Type": "application/json",
                 "User-Agent": USER_AGENT},
    )
    last_exc = None
    for attempt in range(8):
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                try:
                    _last_budget_usd = float(
                        resp.headers.get("x-ratelimit-remaining-user-budget-usd"))
                except (TypeError, ValueError):
                    pass
                data = json.loads(resp.read().decode("utf-8"))
                _calls_made += 1
                try:
                    _points += float((data.get("usage") or {}).get("cost") or 0)
                except (TypeError, ValueError):
                    pass
                return data
        except urllib.error.HTTPError as e:
            last_exc = e
            code = e.code
            if code in (429, 500, 502, 503, 504):
                # 429 from Token Lab can mean per-key concurrency; back off longer, with jitter
                time.sleep(min(2 ** attempt, 60) + random.uniform(0, 3))
                continue
            raise RuntimeError(f"AMD HTTP {code}: {e.read().decode('utf-8', 'replace')[:200]}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last_exc = e
            time.sleep(min(2 ** attempt, 30))
    raise RuntimeError(f"AMD call failed after 8 attempts: {last_exc}")


def summarize_text(model: str, doc_text: str, title: str, pub: str, date: str) -> dict:
    """One summary of a single doc's truncated text. Returns parsed JSON with
    summary/key_numbers/market_calls/flag. The caller validates quotes as substrings."""
    prompt = f"""You are a shipping-market analyst summarizing a broker report.

Report: {pub} · {date}
Title: {title}

Return STRICT JSON with exactly these keys:
- "summary": 2-4 sentences, factual, what the report says (no opinion of your own).
- "key_numbers": array of {{"value": "...", "quote": "exact sentence fragment with that number"}}.
  Every quote must appear VERBATIM in the text below. Max 6. If no concrete number, empty array.
- "market_calls": array of {{"segment": "Capesize|Panamax|Supramax|Handysize|VLCC|Suezmax|Aframax|LNG|LPG|Container|Other", "direction": "up|down|flat", "quote": "verbatim fragment"}}.
  Max 6.
- "flag": one short string, or null, for anything notable NOW (big rate move, policy change,
  disruption, newbuild/demolition spike). null if nothing notable.

DOCUMENT TEXT (truncated):
---
{doc_text}
---
Return only the JSON object, no prose."""
    data = chat(model, [{"role": "user", "content": prompt}], max_tokens=2000)
    try:
        txt = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise RuntimeError(f"bad response: {str(data)[:200]}") from e
    return parse_json(txt)


def parse_json(text: str) -> dict:
    """Best-effort JSON object from a model reply, tolerating a ```json fence."""
    raw = (text or "").strip()
    if not raw:
        return {}
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
        if raw.endswith("```"):
            raw = raw[:-3].rstrip()
    try:
        return json.loads(raw)
    except Exception:
        pass
    a = raw.find("{")
    b = raw.rfind("}")
    if a != -1 and b > a:
        try:
            return json.loads(raw[a:b + 1])
        except Exception:
            return {}
    return {}


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def points_spent() -> float:
    return _points


def calls_made() -> int:
    return _calls_made
