"""Embedding head for the keyless statement scorer.

score_local's word/character model tops out around r=0.79 against the LLM on spot
and r=0.65 on outlook: it counts phrases, it cannot read "rates firmed, but owners
expect the gains to fade". This module adds a sentence-embedding view.

  * Embeddings: NVIDIA NIM nemotron-3.5-embed-8b (4096-d), on the same text the
    LLM saw (dates masked, first 2400 chars). NIM is optional: with no key or no
    answer, score_local falls back to the word model alone.
  * Head: ridge + multinomial logistic + one-layer MLP per score (averaged),
    trained once on every LLM-scored statement and stored as plain numpy weights
    in data/sentiment/emb_head.npz (no pickles, so scikit-learn upgrades cannot
    break it). Daily runs only embed the new statements (seconds).
  * The word model still decides whether a statement has a spot / outlook view.

Out-of-time check (train before 2024, test 2024-2026, 23.4k statements), r vs the LLM:

                    word model            nemotron-embed-1b head   nemotron-embed-8b head
                    r     week  dir       r     week  dir          r     week  dir
    spot            0.790 0.871 86.3%     0.854 0.911 89.8%        0.901 0.940 93.1%
    outlook         0.654 0.715 77.3%     0.722 0.764 81.4%        0.813 0.836 86.6%

    python -m scripts.sentiment.emb_head train   # embed the labelled corpus (~10 min, resumable) and fit
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.sentiment.common import OUT, read_key
from scripts.sentiment.score_v2 import mask_dates

MODEL = "nvidia/nemotron-3.5-embed-8b"
URL = "https://integrate.api.nvidia.com/v1/embeddings"
HEAD = OUT / "emb_head.npz"
W_WORD = 0.0  # weight of the word model in the blend: with the 8b embedder any share of it lowers accuracy (0.3 tested)


def _key() -> str | None:
    for n in ("NIM_API_KEY", "NVIDIA_API_KEY"):
        try:
            k = read_key(n)
        except Exception:
            k = None
        if k:
            return k
    return None


def prep(text: str) -> str:
    return mask_dates(str(text))[:2400].strip() or "empty"


def _post(key: str, texts: list[str]) -> list[list[float]]:
    body = {"model": MODEL, "input": texts, "input_type": "passage", "encoding_format": "float", "truncate": "END"}
    req = urllib.request.Request(URL, json.dumps(body).encode(),
                                 {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        d = json.loads(r.read())
    return [x["embedding"] for x in sorted(d["data"], key=lambda x: x["index"])]


def _embed_batch(key: str, texts: list[str]) -> list:
    """Vectors for one batch; None for a text NIM refuses (content screening, blank)."""
    for attempt in range(5):
        try:
            return _post(key, texts)
        except urllib.error.HTTPError as e:
            if e.code in (400, 422):
                if len(texts) == 1:
                    return [None]
                return [v for t in texts for v in _embed_batch(key, [t])]
            if e.code in (401, 403):
                raise RuntimeError(f"NIM auth failed ({e.code})")
        except Exception:
            pass
        time.sleep(min(60, 4 * 2 ** attempt))
    raise RuntimeError("NIM embeddings: retries exhausted")


def embed(texts: list[str], workers: int = 4) -> np.ndarray | None:
    """(n, 2048) float32, L2-normalised; rows NIM refused are NaN. None if NIM is unavailable."""
    key = _key()
    if not key or not len(texts):
        return None
    texts = [prep(t) for t in texts]
    chunks = [texts[i:i + 32] for i in range(0, len(texts), 32)]
    try:
        with ThreadPoolExecutor(workers) as ex:
            parts = list(ex.map(lambda c: _embed_batch(key, c), chunks))
    except Exception as e:
        print(f"[emb_head] embeddings unavailable: {e}", flush=True)
        return None
    vecs = [v for p in parts for v in p]
    dim = next((len(v) for v in vecs if v is not None), 0)
    if not dim:
        return None
    X = np.array([v if v is not None else [np.nan] * dim for v in vecs], dtype=np.float32)
    return X / np.linalg.norm(X, axis=1, keepdims=True)


# --------------------------------------------------------------------------
# Head: fit with scikit-learn, store / predict with numpy
# --------------------------------------------------------------------------
def _fit_one(X: np.ndarray, y: np.ndarray) -> dict:
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.neural_network import MLPRegressor
    r = Ridge(alpha=1.0).fit(X, y)
    lg = LogisticRegression(C=4.0, max_iter=400).fit(X, y.round().astype(int))
    m = MLPRegressor(hidden_layer_sizes=(512,), alpha=1e-3, early_stopping=True, max_iter=200, random_state=0).fit(X, y)
    return {"r_w": r.coef_, "r_b": np.atleast_1d(r.intercept_),
            "l_w": lg.coef_, "l_b": lg.intercept_, "l_c": lg.classes_.astype(np.float32),
            "m_w0": m.coefs_[0], "m_b0": m.intercepts_[0], "m_w1": m.coefs_[1], "m_b1": m.intercepts_[1]}


def _predict_one(w: dict, X: np.ndarray) -> np.ndarray:
    pr = X @ w["r_w"] + w["r_b"][0]
    z = X @ w["l_w"].T + w["l_b"]
    z = np.exp(z - z.max(axis=1, keepdims=True))
    pc = (z / z.sum(axis=1, keepdims=True)) @ w["l_c"]
    pm = (np.maximum(X @ w["m_w0"] + w["m_b0"], 0) @ w["m_w1"] + w["m_b1"]).ravel()
    return (pr + pc + pm) / 3


def fit(X: np.ndarray, lab: pd.DataFrame) -> dict:
    out = {"model": np.array(MODEL)}
    for k in ("spot", "outlook"):
        m = lab[k].notna().values & ~np.isnan(X[:, 0])
        for n, v in _fit_one(X[m], lab[k].values[m].astype(np.float32)).items():
            out[f"{k}_{n}"] = np.asarray(v, dtype=np.float32)
    return out


def load() -> dict | None:
    if not HEAD.exists():
        return None
    z = np.load(HEAD)
    return {n: z[n] for n in z.files}


def predict(head: dict, X: np.ndarray) -> pd.DataFrame:
    """spot/outlook from the head; NaN where the row has no embedding."""
    out = {}
    ok = ~np.isnan(X[:, 0])
    for k in ("spot", "outlook"):
        w = {n[len(k) + 1:]: v.astype(np.float32) for n, v in head.items() if n.startswith(k + "_")}
        p = np.full(len(X), np.nan, dtype=np.float32)
        if ok.any():
            p[ok] = _predict_one(w, X[ok])
        out[k] = p
    return pd.DataFrame(out)


# --------------------------------------------------------------------------
# Training (run by hand; the daily build only predicts)
# --------------------------------------------------------------------------
def embed_corpus(lab: pd.DataFrame, cache: Path) -> np.ndarray:
    """Embed every labelled statement, resumable through float16 shards in `cache`."""
    cache.mkdir(parents=True, exist_ok=True)
    have = {}
    for f in glob.glob(str(cache / "*.npz")):
        z = np.load(f)
        have.update(zip(z["h"].tolist(), z["v"]))
    todo = lab[~lab.text_hash.isin(have)].drop_duplicates("text_hash")
    print(f"[emb_head] corpus {lab.text_hash.nunique()} statements, {len(have)} cached, {len(todo)} to embed", flush=True)
    key = _key()
    if len(todo) and not key:
        raise SystemExit("NIM_API_KEY / NVIDIA_API_KEY not found")
    for i in range(0, len(todo), 512):
        part = todo.iloc[i:i + 512]
        chunks = [part.iloc[j:j + 32] for j in range(0, len(part), 32)]
        with ThreadPoolExecutor(4) as ex:
            vecs = list(ex.map(lambda c: _embed_batch(key, [prep(t) for t in c.text]), chunks))
        hs, vs = [], []
        for c, v in zip(chunks, vecs):
            for h, e in zip(c.text_hash, v):
                if e is not None:
                    hs.append(h)
                    vs.append(e)
        if hs:
            np.savez(cache / f"{hs[0]}.npz", h=np.array(hs), v=np.array(vs, dtype=np.float16))
            have.update(zip(hs, np.array(vs, dtype=np.float16)))
        print(f"[emb_head] {min(i + 512, len(todo))}/{len(todo)}", flush=True)
    dim = len(next(iter(have.values())))
    X = np.array([have.get(h, np.full(dim, np.nan)) for h in lab.text_hash], dtype=np.float32)
    return X / np.linalg.norm(X, axis=1, keepdims=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["train"])
    ap.add_argument("--cache", default=os.path.join(os.path.expanduser("~"), ".cache", "shipping_emb_" + MODEL.split("/")[-1]))
    a = ap.parse_args(argv)
    from scripts.sentiment.score_local import labelled
    lab = labelled()
    X = embed_corpus(lab, Path(a.cache))
    head = fit(X, lab)
    np.savez_compressed(HEAD, **{n: (v.astype(np.float16) if v.dtype == np.float32 else v) for n, v in head.items()})
    print(f"[emb_head] wrote {HEAD} ({HEAD.stat().st_size / 1e6:.1f} MB) from {int((~np.isnan(X[:, 0])).sum())} statements")


if __name__ == "__main__":
    main()
