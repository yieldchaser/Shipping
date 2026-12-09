"""Keyless fallback scorer for broker statements.

The LLM scorer (score_v2, DeepSeek-V4.1-Flash on AMD Token Lab) is the reference.
API keys expire, so the daily build must not depend on one. This module learns the
LLM's scale from every statement it has already scored (22k+, 2004-2026) and scores
only the statements the LLM has not reached yet. Nothing is stored: the model is
retrained on each run (about a minute on a CI runner), so it keeps up with the
labelled history by itself.

Out-of-time check (train before 2024, test 2024-2026, run `--eval`): spot score
r=0.80 per statement, r=0.85 per segment-week, direction right in 87% of non-zero
statements. Tried and not kept: desk/segment one-hot features (no gain), integer
rounding (worse). Sentence-embedding models were not tried: torch on every CI run
costs minutes and a large download for a few hundredths of correlation.

When emb_head.npz is present and NIM answers, spot/outlook come from the
embedding head (spot r 0.90, outlook r 0.81 out of time; see emb_head.py) and this
word model only decides which views a statement has. Without NIM it runs alone.

Rows it writes are tagged pv="local1" (word model) or "local2" (with embeddings). A later LLM run
re-scores them (it caches by text hash and never saw them), and build_parquet
rewrites the parquet from the LLM cache first, so an LLM score always wins.

    python -m scripts.sentiment.score_local          # fill missing rows in the parquet
    python -m scripts.sentiment.score_local --eval   # out-of-time accuracy report
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd
from scipy.sparse import hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import Ridge, SGDClassifier

from scripts.sentiment import emb_head
from scripts.sentiment.common import OUT

SCORES = OUT / "scores_v2.parquet.gz"
UNITS = OUT / "units.parquet.gz"
PV = "local1"      # word model only
PV_EMB = "local2"  # word model + embedding head (see emb_head.py)


class _Feats:
    def __init__(self):
        self.w = TfidfVectorizer(ngram_range=(1, 3), min_df=3, max_features=200000, sublinear_tf=True, dtype=np.float32)
        self.c = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=5, max_features=200000,
                                 sublinear_tf=True, dtype=np.float32)

    def fit(self, txt):
        return hstack([self.w.fit_transform(txt), self.c.fit_transform(txt)]).tocsr()

    def __call__(self, txt):
        return hstack([self.w.transform(txt), self.c.transform(txt)]).tocsr()


class _Blend:
    def fit(self, X, y):
        self.r = Ridge(alpha=1.0, solver="sparse_cg").fit(X, y)
        # SGD log-loss instead of lbfgs: same accuracy to the third decimal, ~20x faster on 400k features
        self.c = SGDClassifier(loss="log_loss", alpha=1e-5, max_iter=30, tol=1e-4, random_state=0).fit(X, y.round().astype(int))
        return self

    def predict(self, X):
        return 0.5 * self.r.predict(X) + 0.5 * (self.c.predict_proba(X) @ self.c.classes_)


def fit(lab: pd.DataFrame):
    """Return predict(texts) -> DataFrame[spot, outlook, hedge] trained on LLM-labelled rows."""
    f = _Feats()
    X = f.fit(lab.text)
    has_spot = lab.spot.notna().values
    has_ol = lab.outlook.notna().values
    # Each score is the mean of a ridge regression and the expected value of a multinomial
    # logistic model over the integer classes; the blend tracks the LLM better than either.
    m_sp = _Blend().fit(X[has_spot], lab.spot[has_spot])
    m_ol = _Blend().fit(X[has_ol], lab.outlook[has_ol])
    c_sp = SGDClassifier(loss="log_loss", alpha=1e-5, max_iter=30, tol=1e-4, random_state=0).fit(X, has_spot)
    c_ol = SGDClassifier(loss="log_loss", alpha=1e-5, max_iter=30, tol=1e-4, random_state=0).fit(X, has_ol)
    h = lab.hedge.notna().values
    m_h = Ridge(alpha=1.0, solver="sparse_cg").fit(X[h], lab.hedge[h])

    def predict(txt: pd.Series) -> pd.DataFrame:
        Z = f(txt)
        sp = np.clip(m_sp.predict(Z), -5, 5).round(2)  # unrounded: rounding to integers costs ~0.01 r
        ol = np.clip(m_ol.predict(Z), -5, 5).round(2)
        out = pd.DataFrame({
            "spot": np.where(c_sp.predict_proba(Z)[:, 1] >= 0.5, sp, np.nan),
            "outlook": np.where(c_ol.predict_proba(Z)[:, 1] >= 0.5, ol, np.nan),
            "hedge": np.clip(m_h.predict(Z), 0, 1).round(2),
        }, index=txt.index)
        return out
    return predict


def labelled() -> pd.DataFrame:
    s = pd.read_parquet(SCORES)
    return s[s.pv.astype(str).str.startswith("v2")].reset_index(drop=True)


def fill() -> int:
    s = pd.read_parquet(SCORES)
    llm = s[s.pv.astype(str).str.startswith("v2")]
    units = pd.read_parquet(UNITS).drop_duplicates("text_hash")
    todo = units[~units.text_hash.isin(llm.text_hash)].copy()
    if todo.empty:
        print("[score_local] every statement already has an LLM score")
        out = llm
    else:
        pred = fit(llm.reset_index(drop=True))(todo.text)
        pv = pd.Series(PV, index=todo.index)
        head = emb_head.load()
        E = emb_head.embed(todo.text.tolist()) if head is not None else None
        if E is not None:
            pe = emb_head.predict(head, E)
            pe.index = todo.index
            for k in ("spot", "outlook"):
                m = pred[k].notna() & pe[k].notna()
                pred.loc[m, k] = np.clip(emb_head.W_WORD * pred.loc[m, k] + (1 - emb_head.W_WORD) * pe.loc[m, k], -5, 5).round(2)
            pv[pe.spot.notna() | pe.outlook.notna()] = PV_EMB
        print(f"[score_local] embedding head: {'used for ' + str(int((pv == PV_EMB).sum())) if E is not None else 'not available, word model only'}")
        todo = todo.join(pred)
        todo["pv"], todo["drivers"], todo["quote"] = pv, "[]", None
        todo = todo[todo.spot.notna() | todo.outlook.notna()]
        out = pd.concat([llm, todo[llm.columns]], ignore_index=True)
        print(f"[score_local] scored {len(todo)} statements the LLM has not reached "
              f"(of {len(units) - len(llm)} without an LLM score)")
    out.to_parquet(SCORES, compression="gzip", index=False)
    return len(out)


def evaluate(split: str = "2024-01-01") -> dict:
    lab = labelled()
    d = pd.to_datetime(lab.issue_date)
    tr, te = lab[d < split], lab[d >= split].copy()
    p = fit(tr.reset_index(drop=True))(te.text)
    rep = {"train_rows": len(tr), "test_rows": len(te), "split": split}
    for k in ("spot", "outlook"):
        both = te[k].notna() & p[k].notna()
        y, q = te.loc[both, k], p.loc[both, k]
        nz = y != 0
        wk = pd.DataFrame({"y": y, "q": q, "seg": te.loc[both, "segment"],
                           "w": pd.to_datetime(te.loc[both, "issue_date"]).dt.to_period("W")}).groupby(["seg", "w"]).mean(numeric_only=True)
        rep[k] = {"n": int(both.sum()), "r_unit": round(float(np.corrcoef(y, q)[0, 1]), 3),
                  "mae": round(float((y - q).abs().mean()), 2),
                  "direction_ok": round(float(((q[nz] > 0) == (y[nz] > 0)).mean()), 3),
                  "r_week": round(float(np.corrcoef(wk.y, wk.q)[0, 1]), 3),
                  "presence_agree": round(float((te[k].notna() == p[k].notna()).mean()), 3)}
    print(json.dumps(rep, indent=1))
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", action="store_true")
    a = ap.parse_args(argv)
    evaluate() if a.eval else fill()


if __name__ == "__main__":
    main()
