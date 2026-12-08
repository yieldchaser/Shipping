"""Shared helpers for the broker-voice sentiment pipeline (W1).

Scope: scripts/sentiment/*.py only. No API keys are printed, logged or
committed here; keys are read at runtime from ~/.dsh/.credentials.yaml
(refs.AMD_TOKENLAB_API_KEY_2 / _3).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

REPO = Path(__file__).resolve().parent.parent.parent
OUT = REPO / "data" / "sentiment"

SEGMENTS = [
    "Capesize",
    "Panamax",        # incl. Kamsarmax
    "Supramax",       # incl. Ultramax
    "Handysize",
    "VLCC",
    "Suezmax",
    "Aframax",        # incl. LR2
    "MR/LR1",         # clean products
    "LNG",
    "LPG",
    "Containers",
    "S&P",
    "Demolition/Scrap",
]

# Canonical segment aliases (lower-cased, matched against headings / bold labels).
SEG_ALIASES = {
    "capesize": "Capesize",
    "cape": "Capesize",
    "panamax": "Panamax",
    "kamsarmax": "Panamax",
    "pmax": "Panamax",
    "supramax": "Supramax",
    "ultramax": "Supramax",
    "smax": "Supramax",
    "handysize": "Handysize",
    "handymax": "Handysize",
    "handy": "Handysize",
    "vlcc": "VLCC",
    "suezmax": "Suezmax",
    "suez": "Suezmax",
    "aframax": "Aframax",
    "afra": "Aframax",
    "lr2": "Aframax",
    "lr1": "MR/LR1",
    "mr": "MR/LR1",
    "mrs": "MR/LR1",
    "product": "MR/LR1",
    "clean": "MR/LR1",
    "lng": "LNG",
    "lpg": "LPG",
    "vlgc": "LPG",
    "container": "Containers",
    "containership": "Containers",
    "box": "Containers",
    "s&p": "S&P",
    "snp": "S&P",
    "sale and purchase": "S&P",
    "secondhand": "S&P",
    "demolition": "Demolition/Scrap",
    "scrap": "Demolition/Scrap",
    "recycling": "Demolition/Scrap",
    "ship recycling": "Demolition/Scrap",
}

# Only keep these segments per source after rule-splitting (drop S&P / demolition
# for sources whose secondhand content is just a table, and skip whole desks).
SEGMENT_FILTER = {
    "Baltic Exchange": ["Capesize", "Panamax", "Supramax", "Handysize",
                        "VLCC", "Suezmax", "Aframax", "MR/LR1", "LNG", "LPG", "Containers"],
    "Breakwave": ["Capesize", "Panamax", "Supramax", "Handysize",
                  "VLCC", "Suezmax", "Aframax", "MR/LR1"],
    "Drewry": ["Containers"],
    "Poten": ["VLCC", "Suezmax", "Aframax", "MR/LR1", "LNG", "LPG"],
    "Xclusiv": ["Capesize", "Panamax", "Supramax", "Handysize",
                "VLCC", "Suezmax", "Aframax", "MR/LR1", "S&P", "Demolition/Scrap"],
    "Best Oasis": ["Demolition/Scrap"],
    "GMS": ["Demolition/Scrap"],
    "Athenian": ["Demolition/Scrap"],
    "SSY": ["Capesize"],
    "Lion": ["Demolition/Scrap"],
}

# Source dir name -> display name used in units/aggregation.
SOURCE_NAMES = {
    "fearnleys_api": "Fearnleys",
    "fearnleys": "Fearnleys PDF",
    "baltic": "Baltic Exchange",
    "banchero_costa": "Banchero Costa",
    "intermodal": "Intermodal",
    "gibson": "Gibson",
    "affinity": "Affinity",
    "star_asia": "Star Asia",
    "advanced_shipping": "Advanced Shipping",
    "xclusiv": "Xclusiv",
    "clarksons": "Clarksons",
    "breakwave": "Breakwave",
    "drewry": "Drewry",
    "poten": "Poten",
    "signal": "Signal",
    "best_oasis": "Best Oasis",
    "gms": "GMS",
    "athenian": "Athenian",
    "fearnleys-md": "Fearnleys Research",
    "ssy": "SSY",
    "lion": "Lion",
}

RATE_SERIES = {
    "Capesize": ("data/indices/cape_historical.csv", "Date", "Index"),
    "Panamax": ("data/indices/panama_historical.csv", "Date", "Index"),
    "Supramax": ("data/indices/suprama_historical.csv", "Date", "Index"),
    "Handysize": ("data/indices/handysize_historical.csv", "Date", "Index"),
    "VLCC": ("fearnpulse:TANK_VLCC_MEG_FEAST", "date", "rate"),
    "Suezmax": ("fearnpulse:TANK_SUEZMAX_WAFR_UKC", "date", "rate"),
    "Aframax": ("fearnpulse:TANK_AFRAMAX_CBS_USG", "date", "rate"),
    "MR/LR1": ("data/indices/cleantanker_historical.csv", "Date", "Index"),
    "LNG": ("fearnpulse:LNG_BROKER_SPOT_WEST_174K_2_STROKE", "date", "rate"),
    "LPG": ("fearnpulse:LPG_SPOT_VLGC_84_000_CBM", "date", "rate"),
    "Containers": ("data/indices/drewry_wci_historical.csv", "date", "composite_index"),
}


def _creds() -> dict:
    if yaml is None:
        return {}
    f = Path.home() / ".dsh" / ".credentials.yaml"
    if not f.exists():
        return {}
    try:
        return yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _env(name: str) -> str:
    """CI passes keys as environment variables (GitHub secrets)."""
    import os
    return (os.environ.get(name) or "").strip()


def read_key(name: str) -> str:
    """Read a key from the environment (CI) or the credentials file (refs.*, top-level)."""
    cred = _creds()
    key = _env(name) or (cred.get("refs") or {}).get(name) or cred.get(name) or ""
    if not key:
        raise RuntimeError(f"no credential {name}")
    return key


def key_pool(names: list[str]) -> list[str]:
    """All configured keys among `names` (order preserved): environment first, then the credentials file."""
    cred = _creds()
    refs = cred.get("refs") or {}
    out = []
    for n in names:
        k = _env(n) or refs.get(n) or cred.get(n)
        if k and k not in out:
            out.append(k)
    return out


# ---------------------------------------------------------------------------
# LLM client (AMD Token Lab, OpenAI-compatible)
# ---------------------------------------------------------------------------
BASE = "https://api.tokenlab.amd.com/v1/chat/completions"

# Live keys after the 2026-12-04 revocation of _1.._7. _9/_10 are top-level
# entries (not under refs), _8 is in refs. read_key/key_pool read both.
SCORE_KEYS = ["AMD_TOKENLAB_API_KEY_9", "AMD_TOKENLAB_API_KEY_10", "AMD_TOKENLAB_API_KEY_8"]


def amd_keys_all() -> list[str]:
    """Every distinct AMD Token Lab key we can see, in a stable order.

    Sources: the AMD_TOKENLAB_API_KEYS env var (comma/space/newline separated;
    the GitHub secret of that name), then AMD_TOKENLAB_API_KEY and
    AMD_TOKENLAB_API_KEY_1.._40 from env or ~/.dsh/.credentials.yaml.
    Dead keys are not filtered here; see amd_keys_live().
    """
    out = []
    for k in re.split(r"[\s,]+", _env("AMD_TOKENLAB_API_KEYS") or ""):
        if k and k not in out:
            out.append(k)
    names = ["AMD_TOKENLAB_API_KEY"] + [f"AMD_TOKENLAB_API_KEY_{i}" for i in range(1, 41)]
    for k in key_pool(names):
        if k not in out:
            out.append(k)
    return out


def amd_key_status(key: str, model: str = "DeepSeek-V4.1-Flash", timeout_s: int = 60) -> str:
    """One 1-token call. 'ok', 'invalid' (401/403), 'no_points' (429 points
    exhausted), or 'busy' (other 429 / network: keep the key, it may work)."""
    body = {"model": model, "messages": [{"role": "user", "content": "ok"}],
            "max_tokens": 1, "temperature": 0.0, "stream": False}
    req = urllib.request.Request(BASE, data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {key}",
                                          "Content-Type": "application/json",
                                          "User-Agent": "shipping-sentiment/2"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as r:
            r.read()
        return "ok"
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return "invalid"
        if e.code == 429:
            try:
                msg = e.read().decode("utf-8", "replace").lower()
            except Exception:
                msg = ""
            return "no_points" if "point" in msg else "busy"
        return "busy"
    except Exception:
        return "busy"


def amd_keys_live(model: str = "DeepSeek-V4.1-Flash") -> list[str]:
    """amd_keys_all() minus keys that are revoked or out of points right now.
    Prints a count per status (never the keys)."""
    live, tally = [], {}
    for k in amd_keys_all():
        st = amd_key_status(k, model)
        tally[st] = tally.get(st, 0) + 1
        if st in ("ok", "busy"):
            live.append(k)
    print(f"[amd keys] {len(live)} usable of {sum(tally.values())}: "
          + ", ".join(f"{v} {k}" for k, v in sorted(tally.items())), flush=True)
    return live


def chat(model: str, messages: list[dict], max_tokens: int = 900, temperature: float = 0.0,
         key: str | None = None, timeout_s: int = 180) -> dict:
    """One non-streaming chat completion to AMD Token Lab. Returns the JSON body."""
    if key is None:
        key = read_key(SCORE_KEYS[0])
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }
    req = urllib.request.Request(
        BASE,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "shipping-kb/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def call_with_retry(model: str, messages: list[dict], max_tokens: int = 900,
                    temperature: float = 0.0, max_retries: int = 4,
                    keys: list[str] | None = None) -> dict:
    """Call `chat`, rotating through the key pool, retrying 429/5xx with backoff.

    Returns {ok, data, attempts, error, budget_left}. `budget_left` is best-effort
    (the tokenlab endpoint does not always return the header). Never raises."""
    keys = keys or SCORE_KEYS
    pool = key_pool(keys)
    if not pool:
        return {"ok": False, "data": None, "error": "no keys configured",
                "attempts": 0, "budget_left": None}
    last = None
    for attempt in range(max_retries):
        k = pool[attempt % len(pool)]
        try:
            data = chat(model, messages, max_tokens=max_tokens, temperature=temperature, key=k)
            budget = None
            return {"ok": True, "data": data, "attempts": attempt + 1,
                    "error": None, "budget_left": budget}
        except urllib.error.HTTPError as e:
            code = e.code
            headers = getattr(e, "headers", None) or {}
            if code == 429:
                ra = headers.get("Retry-After")
                try:
                    wait = float(ra) if ra else min(2 ** attempt, 30)
                except ValueError:
                    wait = min(2 ** attempt, 30)
                time.sleep(wait)
            elif code >= 500:
                time.sleep(min(2 ** attempt, 30))
            else:
                return {"ok": False, "data": None, "error": f"http_{code}",
                        "attempts": attempt + 1, "budget_left": None}
            last = (code, k)
        except Exception as e:  # network / timeout / decode
            time.sleep(min(2 ** attempt, 30))
            last = (type(e).__name__, e)
    return {"ok": False, "data": None, "error": f"retries_exhausted:{last}",
            "attempts": max_retries, "budget_left": None}


# ---------------------------------------------------------------------------
# Hashing / caching
# ---------------------------------------------------------------------------
def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()


def json_dump(obj, path: Path, **kw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, **kw)


def json_load(path: Path, default=None):
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def clean_text(s: str) -> str:
    """Normalise cp1252 mojibake / U+FFFD to ASCII apostrophes."""
    if not s:
        return s
    out = []
    for ch in s:
        if ch == "�":
            out.append("'")
        elif ord(ch) >= 0x80:
            try:
                out.append(ch.encode("cp1252").decode("cp1252"))
            except Exception:
                out.append(ch)
        else:
            out.append(ch)
    return "".join(out).replace("’", "'").replace("‘", "'")


def norm_ws(s: str) -> str:
    """Collapse whitespace and lowercase (for dedupe keys)."""
    return re.sub(r"\s+", " ", s).strip().lower()


def parse_md_date(text: str) -> str | None:
    """Best-effort date from parsed-MD frontmatter; returns YYYY-MM-DD or None."""
    m = re.search(r"issue_date[:=]\s*[\"']?(\d{4}-\d{2}-\d{2})", text)
    if m:
        return m.group(1)
    m = re.search(r'date:\s*"(\d{4}-\d{2}-\d{2})"', text)
    if m:
        return m.group(1)
    m = re.search(r"date:\s*(\d{4}-\d{2}-\d{2})", text)
    if m:
        return m.group(1)
    return None


def parse_iso_week(date_str: str) -> tuple[int, int] | None:
    """(iso_year, iso_week) from a YYYY-MM-DD string, or None."""
    from datetime import datetime
    try:
        d = datetime.strptime(date_str[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    y, w, _ = d.isocalendar()
    return y, w
