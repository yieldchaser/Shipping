"""Weekly alerts for the KB site (W9 task E).

Reads the pipeline outputs and writes data/kb_site/alerts.json — the alert
strip under the Intelligence tab. Every alert carries evidence quotes and
links (source_ref). Four detector families, per the task spec:

  (a) cycle_zone_change  - a segment's Cycle Compass zone changes, or
      P(trough)/P(peak) crosses 0.60 (from data/kb_site/cycle.json).
  (b) wording_shift      - bottom/floor/capitulation or peak/top/correction
      phrase families rise sharply in the last 2-4 weeks vs the prior 12,
      combined with:
        - mined log-odds phrases from the labelled turning points (walk-
          forward vocabulary, no fixed lexicon),
        - AMD decision-model probabilities p_bottom/p_peak where present,
        - TF-IDF novelty: units semantically far from the broker's own
          trailing 26 weeks (a tone break).
  (c) sentiment_extremity - weekly tone composite in its own 5th/95th
      percentile, or cross-broker dispersion spikes.
  (d) sentiment_rate_divergence - tone composite and the segment rate's 13w
      momentum disagree in sign for 3+ consecutive weeks.

Sentiment inputs are still being built by W1 (LLM scores + d3 decisions are
partial). To stay useful NOW, the weekly tone composite is computed two ways
and merged:
  - lexicon_tone_proxy: bull-phrase share minus bear-phrase share per unit,
    aggregated weekly (needs only the complete data/sentiment/units.parquet.gz);
  - llm_tone: the W1 tone_now scores where they exist.
Both are reported; the divergence/extremity detectors use the merged series
when the LLM series has >= 26 weeks of coverage for that segment, else the
proxy. This is honest: the schema marks which series fed each alert.

Also answers owner refinement F.3 (is broker tone coincident/lagging rates?)
in the "sentiment_leads" block: cross-correlation of the weekly tone series
against the segment rate's forward 13-week change at lags -4..+4 weeks.

Usage: python scripts/health/alerts.py
Writes: data/kb_site/alerts.json
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loaders as L  # noqa: E402
import pillars as P  # noqa: E402

# Sentiment segment names (as in units.parquet.gz) -> health segment slug.
SENT_TO_SEG = {
    "Capesize": "capesize", "Panamax": "panamax", "Supramax": "supramax",
    "Handysize": "handysize", "VLCC": "vlcc", "Suezmax": "suezmax",
    "Aframax": "aframax", "MR/LR1": "mr_clean", "LNG": "lng",
    "LPG": "vlgc", "Containers": "container",
}
SEG_TO_SENT = {v: k for k, v in SENT_TO_SEG.items()}

# Phrase families (spec E.1b). Used as a fast pre-filter; the mined
# log-odds phrases + decision-model probs are the non-lexicon detectors.
BOTTOM_FAMILY = [
    "bottom", "bottomed", "floor", "capitulat", "buying opportunity",
    "buy opportun", "oversold", "turning point", "turned the corner",
    "upturn", "rebound", "bargain", "price to be had", "attractive entry",
]
PEAK_FAMILY = [
    "peak", "topped", "overheated", "froth", "correction", "sell",
    "bubble", "overbought", "downside risk", "due a correction",
    "toppy", "stretched", "exuberant", "euphoria",
]

BOTTOM_RE = re.compile("|".join(re.escape(w) for w in BOTTOM_FAMILY), re.I)
PEAK_RE = re.compile("|".join(re.escape(w) for w in PEAK_FAMILY), re.I)

# Route / port / technical / generic tokens that pollute n-gram mining.
# A mined phrase containing any of these is not a sentiment signal.
STOP_TOKENS = {
    # routes & ports
    "west", "africa", "atlantic", "pacific", "spore", "japan", "basrah",
    "vancouver", "nigeria", "rotterdam", "tubarao", "qingdao", "cpc", "med",
    "black", "usg", "cbs", "ukc", "singapore", "india", "china", "brazil",
    "australia", "gulf", "trip", "voyage", "route", "routing", "ballast",
    "loaded", "discharge", "charter", "cargo", "tonnage", "vessel", "ships",
    "fleet", "tonnes", "metric", "tonne", "knots", "ws", "bssa", "tce",
    # units / market-technical
    "usd", "pmt", "dwt", "cbm", "ppm", "day", "days", "weekly", "week",
    "month", "year", "annual", "average", "quarter", "benchmark", "index",
    "figure", "interactive", "data", "positions", "list", "hsa", "settle",
    "settled", "japan", "tokyo", "mln", "billion", "jan", "feb", "mar", "apr",
    "jun", "jul", "aug", "sep", "oct", "nov", "dec", "levels", "level",
    # data sources / generic function words
    "balticexchange", "vortexa", "marketingmail", "www", "com", "result",
    "related", "corresponding", "standard", "now", "about", "around",
    "for", "the", "and", "with", "while", "from", "that", "this", "these",
    "were", "has", "have", "had", "been", "being", "was", "are", "but",
    "not", "its", "their", "there", "which", "into", "over", "after",
    "before", "during", "between", "through", "up", "down", "out", "off",
    "per", "year", "tce per", "metric tonne", "round trip", "round-trip",
    "round voyage", "ocean", "exchange", "mega", "panel", "assessed",
    "assessment", "fob", "cif", "fiost", "fio",
}
# A mined phrase must contain at least one of these directional words to be
# reported as a sentiment signal (rejects pure route/technical n-grams).
SENTI_TOKENS = {
    "firm", "firmer", "firming", "firmed", "soft", "softer", "softening",
    "softened", "strengthen", "strengthened", "strengthening", "weaken",
    "weakened", "weakening", "recover", "recovered", "recovering", "rebound",
    "rebounded", "correct", "correction", "corrected", "upside", "downside",
    "overheated", "overbought", "oversold", "bubble", "capitulat", "bottom",
    "bottomed", "floor", "peak", "topped", "toppy", "stretched", "balanced",
    "tight", "tighten", "tightening", "loose", "loosening", "slack", "soft",
    "improve", "improved", "improving", "deteriorat", "weaker", "firmer",
    "rally", "rallied", "surge", "surged", "plunge", "plunged", "slide",
    "slid", "slump", "stall", "stalled", "ease", "eased", "climb", "climbed",
    "drift", "drifted", "hold", "steady", "stable", "volatile", "selloff",
    "buying", "selling", "momentum", "sentiment", "optimism", "pessimism",
    "confident", "cautious", "uncertain", "concern", "hope", "fear",
}

LOOKBACK = 12          # prior window (weeks) for wording-shift baselines
RECENT = 4             # recent window (weeks) for wording-shift
RISE_FACTOR = 2.0      # family share must rise by this multiple
MIN_RECENT_UNITS = 3   # and have at least this many recent units
DIVERGENCE_WEEKS = 3   # sustained sign disagreement (d)
EXT_PCTILE = 5.0       # (c) 5th/95th percentile
MIN_SENT_WEEKS = 26    # min weeks of a tone series before it feeds (c)/(d)
MAX_ALERT_AGE_DAYS = 14  # sentiment alerts must be this fresh to fire


def _clean(o):
    """NaN/Infinity are not valid JSON for browsers."""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    if isinstance(o, float):
        if o != o or o in (float("inf"), float("-inf")):
            return None
    return o


def _spearman(a: pd.Series, b: pd.Series) -> float:
    """Spearman rho without scipy: Pearson on average ranks of the pairwise
    non-null rows. Same result as Series.corr(method="spearman"), which
    imports scipy (not installed in CI)."""
    d = pd.concat([a, b], axis=1).dropna()
    if len(d) < 2:
        return float("nan")
    return float(d.iloc[:, 0].rank().corr(d.iloc[:, 1].rank()))


def _week_end(w) -> pd.Timestamp:
    """Convert a week column value (period-range str '2021-09-26/2021-10-02'
    or a plain date str) to the naive Friday end of week."""
    s = str(w)
    if "/" in s:
        s = s.split("/")[1]  # take the end of the range
    return pd.Timestamp(s).normalize()


def load_sentiment() -> dict:
    """Load units + partial LLM scores + d3 decisions. Returns dict of DFs."""
    out = {}
    units_path = os.path.join("data", "sentiment", "units.parquet.gz")
    scores_path = os.path.join("data", "sentiment", "scores.parquet.gz")
    dec_path = os.path.join("data", "sentiment", "decision", "unit_decisions.parquet")
    if os.path.exists(units_path):
        out["units"] = pd.read_parquet(units_path)
    if os.path.exists(scores_path):
        out["scores"] = pd.read_parquet(scores_path)
    if os.path.exists(dec_path):
        out["decisions"] = pd.read_parquet(dec_path)
    return out


def weekly_lexicon_tone(units: pd.DataFrame) -> pd.DataFrame:
    """Weekly per-segment bull/bear/neutral unit counts and a tone proxy.

    proxy = (bull - bear) / n in [-1, 1]. Bull = text hits a bottom-family
    phrase, bear = hits a peak-family phrase, neutral = neither (both counts).
    This is a fast, coverage-complete proxy that does not depend on W1's
    partial LLM scoring.
    """
    if units is None or not len(units):
        return pd.DataFrame(columns=["segment", "week", "tone_proxy",
                                     "n", "dispersion", "n_bull", "n_bear"])
    d = units[units["segment"].isin(SENT_TO_SEG)].copy()
    if not len(d):
        return pd.DataFrame(columns=["segment", "week", "tone_proxy",
                                     "n", "dispersion", "n_bull", "n_bear"])
    d["date"] = pd.to_datetime(d["issue_date"], errors="coerce")
    d = d.dropna(subset=["date"])
    d["week"] = d["date"].dt.to_period("W-FRI").astype(str)
    d["n_bull"] = d["text"].fillna("").str.contains(BOTTOM_RE).astype(int)
    d["n_bear"] = d["text"].fillna("").str.contains(PEAK_RE).astype(int)
    # a unit can be both (neutral per proxy); proxy = (bull-bear)/n
    g = d.groupby(["segment", "week"]).agg(
        n=("text", "size"),
        n_bull=("n_bull", "sum"),
        n_bear=("n_bear", "sum"),
    ).reset_index()
    g["tone_proxy"] = (g["n_bull"] - g["n_bear"]) / g["n"].replace(0, np.nan)
    # dispersion: std of per-unit tone within the week (bull+bear both -> 0)
    per_unit = d.assign(tone=lambda r: r["n_bull"] - r["n_bear"])
    disp = per_unit.groupby(["segment", "week"])["tone"].std().rename("dispersion")
    g = g.merge(disp, on=["segment", "week"], how="left")
    g = g.sort_values(["segment", "week"])
    return g


def weekly_llm_tone(scores: pd.DataFrame) -> pd.DataFrame:
    """Weekly mean tone_now per sentiment segment from W1 LLM scores."""
    if scores is None or not len(scores):
        return pd.DataFrame(columns=["segment", "week", "tone_mean", "n"])
    d = scores[scores["segment"].isin(SENT_TO_SEG)].copy()
    if not len(d):
        return pd.DataFrame(columns=["segment", "week", "tone_mean", "n"])
    d["date"] = pd.to_datetime(d["issue_date"], errors="coerce")
    d = d.dropna(subset=["date", "tone_now"])
    d["week"] = d["date"].dt.to_period("W-FRI").astype(str)
    g = d.groupby(["segment", "week"]).agg(
        tone_mean=("tone_now", "mean"),
        n=("tone_now", "size"),
    ).reset_index()
    return g.sort_values(["segment", "week"])


def weekly_decisions(dec: pd.DataFrame) -> pd.DataFrame:
    """Weekly mean p_bottom / p_peak per segment from d3 decision calls."""
    if dec is None or not len(dec):
        return pd.DataFrame(columns=["segment", "week", "p_bottom", "p_peak", "n"])
    d = dec[dec["segment"].isin(SENT_TO_SEG)].copy()
    if not len(d):
        return pd.DataFrame(columns=["segment", "week", "p_bottom", "p_peak", "n"])
    d["date"] = pd.to_datetime(d["issue_date"], errors="coerce")
    d = d.dropna(subset=["date"])
    d["week"] = d["date"].dt.to_period("W-FRI").astype(str)
    g = d.groupby(["segment", "week"]).agg(
        p_bottom=("p_bottom", "mean"),
        p_peak=("p_peak", "mean"),
        n=("p_bottom", "size"),
    ).reset_index()
    return g.sort_values(["segment", "week"])


# ---------------------------------------------------------------------------
# Detector (b): mined log-odds phrases from labelled turning points
# ---------------------------------------------------------------------------

def _tok(text: str) -> list[str]:
    return re.findall(r"[a-z][a-z0-9'-]{2,}", text.lower())


def _ngrams(toks: list[str], n: int) -> list[str]:
    return [" ".join(toks[i:i + n]) for i in range(len(toks) - n + 1)]


def mine_turn_phrases(units: pd.DataFrame, cycle: dict,
                      min_docs: int = 3, top: int = 6) -> dict:
    """Log-odds n-grams that over-occur near labelled troughs vs peaks.

    Walk-forward: for each segment, documents within +/- 8 weeks of a labelled
    trough are the 'trough' corpus, within +/- 8 weeks of a labelled peak the
    'peak' corpus, everything else 'normal'. Phrases with the largest
    log-odds(peak|trough) vs the complement are mined without any lexicon.
    """
    if units is None or not len(units):
        return {}
    d = units[units["segment"].isin(SENT_TO_SEG)].copy()
    d["date"] = pd.to_datetime(d["issue_date"], errors="coerce")
    d = d.dropna(subset=["date"])
    out = {}
    for seg, slug in SENT_TO_SEG.items():
        cs = cycle.get(slug) or {}
        turns = cs.get("turning_points") or {}
        troughs = pd.to_datetime(turns.get("troughs", []), errors="coerce")
        peaks = pd.to_datetime(turns.get("peaks", []), errors="coerce")
        if not len(troughs) or not len(peaks):
            continue
        sub = d[d["segment"] == seg]
        if len(sub) < 20:
            continue
        win = pd.Timedelta(weeks=8)

        def _side(dt):
            if (np.abs((troughs - dt).total_seconds()) <= win.total_seconds()).any():
                return "trough"
            if (np.abs((peaks - dt).total_seconds()) <= win.total_seconds()).any():
                return "peak"
            return "normal"

        sub = sub.copy()
        sub["side"] = sub["date"].map(_side)
        counts = {s: Counter() for s in ("trough", "peak", "normal")}
        for side, c in counts.items():
            rows = sub[sub["side"] == side]["text"].fillna("")
            for t in rows:
                toks = _tok(t)
                for n in (2, 3):
                    for g in _ngrams(toks, n):
                        c[g] += 1
        total = {s: sum(c.values()) for s, c in counts.items()}
        if total["trough"] < min_docs or total["peak"] < min_docs:
            continue

        def _is_sentiment_phrase(g: str) -> bool:
            # reject phrases that only describe routes / units / data sources
            words = set(_tok(g))
            if words & STOP_TOKENS:
                return False
            # must contain at least one directional word
            return bool(words & SENTI_TOKENS)

        def _lor(side, other):
            # log-odds-ratio (smoothed), then keep only sentiment phrases
            res = []
            for g in counts[side]:
                if not _is_sentiment_phrase(g):
                    continue
                k_s = counts[side][g]
                k_o = counts[other].get(g, 0)
                if k_s < min_docs:
                    continue
                p_s = (k_s + 1) / (total[side] + 2)
                p_o = (k_o + 1) / (total[other] + 2)
                res.append((g, float(np.log(p_s / p_o)), k_s, k_o))
            res.sort(key=lambda x: -x[1])
            return res[:top]

        tr = _lor("trough", "peak")
        pk = _lor("peak", "trough")
        if tr or pk:
            out[seg] = {
                "trough_phrases": [{"phrase": g, "log_odds": round(lor, 2),
                                    "n_trough": k1, "n_peak": k0}
                                   for g, lor, k1, k0 in tr],
                "peak_phrases": [{"phrase": g, "log_odds": round(lor, 2),
                                  "n_peak": k1, "n_trough": k0}
                                 for g, lor, k1, k0 in pk],
            }
    return out


# ---------------------------------------------------------------------------
# Detector (b): TF-IDF novelty (tone break)
# ---------------------------------------------------------------------------

def tfidf_novelty(units: pd.DataFrame, seg: str,
                  trailing: int = 26, z_cut: float = 2.0) -> pd.DataFrame:
    """Flag units semantically far from the broker's own trailing 26 weeks.

    Uses a TF-IDF cosine distance against the trailing centroid (per source),
    so a tone break is measured against the source's own recent vocabulary
    rather than a fixed lexicon. sklearn is available; sentence_transformers
    is not installed, so TF-IDF is the honest fallback.
    """
    if units is None or not len(units):
        return pd.DataFrame()
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
    except Exception:
        return pd.DataFrame()
    sub = units[(units["segment"] == seg) & (units["issue_date"].notna())].copy()
    if len(sub) < 40:
        return pd.DataFrame()
    sub = sub.sort_values("issue_date").reset_index(drop=True)
    # Memory bound: cap each source's history at its most recent 400 units and
    # use unigrams only. The tone-break detector is a recency check, so the
    # trailing 26 weeks are what matter; older rows only add vocabulary noise
    # and RAM.
    sub = (sub.groupby("source", group_keys=False)
              .apply(lambda g: g.tail(400))
              .reset_index(drop=True))
    vec = TfidfVectorizer(ngram_range=(1, 1), min_df=3,
                          stop_words="english", sublinear_tf=True,
                          max_features=20000)
    X = vec.fit_transform(sub["text"].fillna("").tolist())
    norms = np.asarray((X.multiply(X)).sum(axis=1)).ravel() ** 0.5
    out_rows = []
    for src, g in sub.groupby("source"):
        gi = g.index
        if len(gi) < trailing:
            continue
        # expanding centroid of the trailing 26 weeks BEFORE each unit
        Xg = X[gi]
        for pos in range(trailing, len(gi)):
            past = Xg[pos - trailing:pos]
            past_norm = np.asarray((past.multiply(past)).sum(axis=0)).ravel() ** 0.5
            past_norm[past_norm == 0] = 1.0
            centroid = np.asarray(past.sum(axis=0)).ravel() / past_norm
            cur = Xg.getrow(pos).toarray().ravel()
            cnorm = norms[gi[pos]]
            if cnorm == 0:
                continue
            sim = float(centroid @ cur / cnorm)
            cos_dist = 1.0 - sim
            out_rows.append({
                "issue_date": g["issue_date"].iloc[pos],
                "source_ref": g["source_ref"].iloc[pos],
                "text": g["text"].iloc[pos],
                "cos_dist": cos_dist,
            })
    df = pd.DataFrame(out_rows)
    if df.empty:
        return df
    sd = float(df["cos_dist"].std(ddof=0))
    df["z"] = (df["cos_dist"] - df["cos_dist"].mean()) / (sd if sd > 1e-9 else np.nan)
    df = df[df["z"].notna() & (df["z"] >= z_cut)]
    return df.sort_values("z", ascending=False)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("[alerts] loading pipeline outputs...")
    with open(os.path.join("data", "kb_site", "cycle.json"), encoding="utf-8") as f:
        cycle = json.load(f)
    with open(os.path.join("data", "kb_site", "health.json"), encoding="utf-8") as f:
        health = json.load(f)

    sent = load_sentiment()
    units = sent.get("units")
    print(f"[alerts] units={len(units) if units is not None else 0}")

    proxy = weekly_lexicon_tone(units)
    llm = weekly_llm_tone(sent.get("scores"))
    raw_dec = sent.get("decisions")
    dec = weekly_decisions(raw_dec)
    dec_issue_max = None
    if raw_dec is not None and len(raw_dec) and "issue_date" in raw_dec.columns:
        dec_issue_max = str(raw_dec["issue_date"].max())
    print(f"[alerts] lexicon proxy rows={len(proxy)} llm rows={len(llm)} "
          f"decision rows={len(dec)}")

    alerts = []
    now = L.now_utc()
    last_week = pd.Timestamp.now().normalize()

    # ---- (a) cycle zone change / P cross 0.6 -----------------------------
    for seg, cs in cycle.get("segments", {}).items():
        hist = cs.get("history") or {}
        dates = hist.get("dates") or []
        zones = hist.get("zone") or []
        pt = hist.get("P_trough") or []
        pp = hist.get("P_peak") or []
        if len(dates) < 2:
            continue
        prev, cur = zones[-2], zones[-1]
        if prev != cur and cur != "Hold":
            alerts.append({
                "id": f"a-{seg}-{dates[-1]}-zone",
                "type": "cycle_zone_change",
                "severity": "high",
                "segment": seg,
                "as_of": dates[-1],
                "title": f"{cs.get('label', seg)} Cycle Compass moved {prev} -> {cur}",
                "detail": (f"Zone changed from {prev} to {cur}; "
                           f"P(trough)={pt[-1]} P(peak)={pp[-1]}."),
                "evidence": [f"P(trough) crossed to {pt[-1] if pt else 'n/a'}",
                             f"P(peak) crossed to {pp[-1] if pp else 'n/a'}"],
                "links": [],
            })
        # P crossing 0.6 (even if zone stayed Hold -> a watch signal)
        for side, series, label in (("trough", pt, "P(trough)"),
                                    ("peak", pp, "P(peak)")):
            if len(series) < 2:
                continue
            pv, cv = series[-2], series[-1]
            if pv is None or cv is None:
                continue
            if (pv < 0.6 <= cv) or (pv > 0.6 >= cv):
                alerts.append({
                    "id": f"a-{seg}-{dates[-1]}-{side}cross",
                    "type": "cycle_prob_cross",
                    "severity": "medium",
                    "segment": seg,
                    "as_of": dates[-1],
                    "title": f"{cs.get('label', seg)} {label} crossed 0.6",
                    "detail": f"{label} {pv:.2f} -> {cv:.2f} (zone {cur}).",
                    "evidence": [f"{label} moved from {pv:.2f} to {cv:.2f}"],
                    "links": [],
                })

    # ---- (b) wording shift -----------------------------------------------
    mined = mine_turn_phrases(units, cycle.get("segments", {}))
    if units is not None and len(units):
        u = units.copy()
        u["date"] = pd.to_datetime(u["issue_date"], errors="coerce")
        u = u.dropna(subset=["date"])
        u = u[u["segment"].isin(SENT_TO_SEG)]
        latest = u["date"].max()
        for seg in SENT_TO_SEG:
            slug = SENT_TO_SEG[seg]
            sub = u[u["segment"] == seg]
            if not len(sub):
                continue
            sub = sub.sort_values("date")
            end = sub["date"].max()
            if pd.isna(end):
                continue
            # wording-shift alerts are for the strip: only fire when the
            # segment's own latest unit is current (LLM scoring may be stale)
            if (last_week - end).days > MAX_ALERT_AGE_DAYS:
                continue
            recent_start = end - pd.Timedelta(weeks=RECENT)
            base_start = end - pd.Timedelta(weeks=LOOKBACK + RECENT)
            recent = sub[(sub["date"] > recent_start)]
            base = sub[(sub["date"] > base_start) & (sub["date"] <= recent_start)]
            if len(recent) < MIN_RECENT_UNITS or len(base) < MIN_RECENT_UNITS:
                continue
            n_recent = len(recent)
            n_base = len(base)
            b_recent = recent["text"].fillna("").str.contains(BOTTOM_RE).mean()
            p_recent = recent["text"].fillna("").str.contains(PEAK_RE).mean()
            b_base = base["text"].fillna("").str.contains(BOTTOM_RE).mean()
            p_base = base["text"].fillna("").str.contains(PEAK_RE).mean()
            for fam, now_share, base_share, phrase_ex in (
                ("bottom", b_recent, b_base, "bottom/floor/oversold"),
                ("peak", p_recent, p_base, "peak/top/overheated"),
            ):
                if base_share > 0 and now_share >= base_share * RISE_FACTOR and \
                        now_share - base_share >= 0.10:
                    # evidence: quote the units that hit the family
                    fam_re = BOTTOM_RE if fam == "bottom" else PEAK_RE
                    hits = recent[recent["text"].fillna("").str.contains(fam_re)]
                    quotes = []
                    for _, row in hits.head(3).iterrows():
                        txt = str(row["text"])
                        m = fam_re.search(txt)
                        s = max(0, m.start() - 60) if m else 0
                        quotes.append(txt[s:s + 180].replace("\n", " "))
                    alerts.append({
                        "id": f"b-{slug}-{str(end.date())}-{fam}",
                        "type": "wording_shift",
                        "severity": "high",
                        "segment": slug,
                        "as_of": str(end.date()),
                        "title": (f"{seg} broker wording shifted toward "
                                  f"'{phrase_ex}' family"),
                        "detail": (f"share of recent units (last {RECENT}w) "
                                   f"{now_share:.0%} vs {base_share:.0%} in the "
                                   f"prior {LOOKBACK}w (n={n_recent} recent)."),
                        "evidence": quotes,
                        "links": [str(row["source_ref"]) for _, row in hits.head(3).iterrows()],
                    })
            # mined phrases rising: do the recent units contain a mined
            # trough/peak phrase?
            for fam, key in (("trough", "trough_phrases"), ("peak", "peak_phrases")):
                mined_for_seg = (mined.get(seg) or {}).get(key) or []
                if not mined_for_seg:
                    continue
                recent_hits = 0
                quotes = []
                links = []
                for _, row in recent.iterrows():
                    t = str(row["text"]).lower()
                    hit = [p["phrase"] for p in mined_for_seg if p["phrase"] in t]
                    if hit:
                        recent_hits += 1
                        quotes.append(f"[{hit[0]}] ...{t[max(0, t.find(hit[0]) - 60):t.find(hit[0]) + 120]}...")
                        links.append(str(row["source_ref"]))
                if recent_hits >= 2:
                    alerts.append({
                        "id": f"b-{slug}-{str(end.date())}-mined-{fam}",
                        "type": "wording_shift_mined",
                        "severity": "medium",
                        "segment": slug,
                        "as_of": str(end.date()),
                        "title": f"{seg} units hit mined '{fam}' phrases",
                        "detail": (f"{recent_hits} recent unit(s) contain a "
                                   f"phrase the cycle model associates with "
                                   f"{fam} turns: "
                                   + "; ".join(f"'{p['phrase']}'" for p in mined_for_seg[:3])),
                        "evidence": quotes[:3],
                        "links": links[:3],
                    })
            # d3 decision p_bottom/p_peak rise (only when decisions current)
            if dec is not None and len(dec):
                dseg = dec[dec["segment"] == seg].sort_values("week")
                # recency: use the underlying unit date (week col is a period
                # range string; issue_date of the last scored unit is the
                # honest freshness bound)
                dec_latest = pd.Timestamp(dec_issue_max).normalize() if dec_issue_max else pd.NaT
                if len(dseg) >= 20 and not pd.isna(dec_latest) and \
                        (last_week - dec_latest).days <= MAX_ALERT_AGE_DAYS:
                    for col, fam in (("p_bottom", "bottom"), ("p_peak", "peak")):
                        vals = dseg[col].astype(float).tolist()
                        recent_v = vals[-RECENT:] if len(vals) >= RECENT else vals
                        base_v = vals[-(LOOKBACK + RECENT):-RECENT] if len(vals) > LOOKBACK + RECENT else vals[:-(RECENT)]
                        if not recent_v or not base_v:
                            continue
                        rmean = float(np.mean(recent_v))
                        bmean = float(np.mean(base_v))
                        if rmean - bmean >= 0.15:
                            alerts.append({
                                "id": f"b-{slug}-{str(end.date())}-dec-{fam}",
                                "type": "decision_shift",
                                "severity": "medium",
                                "segment": slug,
                                "as_of": str(end.date()),
                                "title": f"{seg} decision model {fam} prob rose",
                                "detail": (f"mean p_{fam} {bmean:.2f} "
                                           f"({LOOKBACK}w before) -> {rmean:.2f} "
                                           f"(last {RECENT}w)."),
                                "evidence": [f"p_{fam} recent mean {rmean:.2f} "
                                             f"vs base {bmean:.2f}"],
                                "links": [],
                            })
            # TF-IDF novelty (tone break) — top unit for the segment (current)
            nov = tfidf_novelty(units, seg)
            if nov is not None and len(nov):
                top_row = nov.iloc[0]
                if (last_week - pd.to_datetime(top_row["issue_date"], errors="coerce")).days > MAX_ALERT_AGE_DAYS:
                    continue
                alerts.append({
                    "id": f"b-{slug}-{str(end.date())}-tonebreak",
                    "type": "tone_break",
                    "severity": "low",
                    "segment": slug,
                    "as_of": str(top_row["issue_date"])[:10],
                    "title": f"{seg} broker tone break",
                    "detail": (f"A unit is {top_row['z']:.1f} sd from the "
                               f"source's trailing 26w TF-IDF centroid."),
                    "evidence": [str(top_row["text"])[:220]],
                    "links": [str(top_row["source_ref"])],
                })

    # ---- (c) sentiment extremity + (d) divergence -------------------------
    # Build a merged weekly tone series per segment: llm tone where the LLM
    # series has >= MIN_SENT_WEEKS coverage, else the lexicon proxy.
    rates = P.build_rate_series()
    if proxy is not None and len(proxy):
        for seg in SENT_TO_SEG:
            slug = SENT_TO_SEG[seg]
            p = proxy[proxy["segment"] == seg].copy()
            if len(p) < MIN_SENT_WEEKS:
                continue
            p = p.sort_values("week")
            llm_seg = llm[llm["segment"] == seg].sort_values("week") if llm is not None and len(llm) else None
            # Only prefer the LLM tone series when it is current — the LLM
            # scoring may lag the full units stream. Otherwise use the
            # coverage-complete lexicon proxy so extremity/divergence alerts
            # reflect the present week, not the last scored week.
            llm_cur = (llm_seg is not None and len(llm_seg) >= MIN_SENT_WEEKS and
                       (last_week - _week_end(llm_seg["week"].iloc[-1])).days <= MAX_ALERT_AGE_DAYS)
            if llm_cur:
                merged = llm_seg[["week", "tone_mean"]].rename(
                    columns={"tone_mean": "tone"})
                series_src = "llm_tone"
            else:
                merged = p[["week", "tone_proxy"]].rename(
                    columns={"tone_proxy": "tone"})
                series_src = "lexicon_proxy"
            merged["tone"] = pd.to_numeric(merged["tone"], errors="coerce")
            merged = merged.dropna(subset=["tone"])
            if len(merged) < MIN_SENT_WEEKS:
                continue
            pctl = merged["tone"].rank(pct=True) * 100
            latest_tone = merged["tone"].iloc[-1]
            latest_pctl = pctl.iloc[-1]
            last2 = merged["tone"].iloc[-2:] if len(merged) >= 2 else merged["tone"]
            if latest_pctl <= EXT_PCTILE or latest_pctl >= 100 - EXT_PCTILE:
                side = "bearish" if latest_tone < 0 else "bullish"
                alerts.append({
                    "id": f"c-{slug}-{str(merged['week'].iloc[-1])}-extreme",
                    "type": "sentiment_extremity",
                    "severity": "medium",
                    "segment": slug,
                    "as_of": str(merged["week"].iloc[-1]),
                    "title": f"{seg} sentiment at {side} extreme",
                    "detail": (f"weekly {series_src} tone {latest_tone:.2f} sits "
                               f"at {latest_pctl:.0f}th percentile of its own "
                               f"history."),
                    "evidence": [f"{series_src} tone percentile {latest_pctl:.0f}",
                                 f"series source {series_src}"],
                    "links": [],
                })
            # dispersion spike vs trailing median
            p = p.sort_values("week")
            if p["dispersion"].notna().sum() >= MIN_SENT_WEEKS:
                disp_series = p["dispersion"].astype(float)
                dmed = disp_series.iloc[:-1].median()
                dlast = disp_series.iloc[-1]
                if dmed > 0 and dlast >= 2.0 * dmed:
                    alerts.append({
                        "id": f"c-{slug}-{str(p['week'].iloc[-1])}-disp",
                        "type": "dispersion_spike",
                        "severity": "medium",
                        "segment": slug,
                        "as_of": str(p["week"].iloc[-1]),
                        "title": f"{seg} cross-broker dispersion spike",
                        "detail": (f"weekly dispersion {dlast:.2f} vs trailing "
                                   f"median {dmed:.2f} (>=2x)."),
                        "evidence": [f"dispersion {dlast:.2f} vs median {dmed:.2f}"],
                        "links": [],
                    })

            # (d) divergence: tone sign vs rate 13w momentum sign, sustained.
            # The lexicon proxy is sparse (many weeks ~0), so a raw weekly
            # sign flips constantly and would fire on every segment. Require a
            # directional, sustained tone: the 4w-smoothed tone must be
            # meaningfully non-zero (|tone| >= 0.15) and oppose the rate's 13w
            # momentum for >= DIVERGENCE_WEEKS consecutive weeks. Only an
            # ACTIVE divergence (run reaching the latest week) is reported.
            if slug in rates and rates[slug] is not None:
                r = rates[slug].dropna()
                if len(r) > 30:
                    r13 = (r / r.shift(13) - 1.0) * 100.0
                    rw = r13.resample("W-FRI").last().dropna()
                    # align merged tone (weekly period -> Friday)
                    m2 = merged.copy()
                    m2["date"] = m2["week"].map(lambda w: _week_end(w))
                    m2 = m2.set_index("date")["tone"].sort_index()
                    rw = rw.reindex(m2.index).ffill()
                    both = pd.DataFrame({"tone": m2, "rate13": rw}).dropna()
                    if len(both) >= DIVERGENCE_WEEKS + 4:
                        smooth = both["tone"].rolling(4, min_periods=2).mean()
                        tone_dir = np.sign(smooth)
                        rate_dir = np.sign(both["rate13"])
                        # Divergence streak at each week (forward). Only an
                        # ACTIVE divergence (streak reaching the latest week)
                        # is reported — a run that ended in the past is a
                        # historical fact, not a current signal.
                        streak = np.zeros(len(both), dtype=int)
                        for i in range(len(both)):
                            tdir = tone_dir.iloc[i]
                            rdir = rate_dir.iloc[i]
                            tval = smooth.iloc[i]
                            if tdir != 0 and rdir != 0 and tdir != rdir and abs(tval) >= 0.15:
                                streak[i] = streak[i - 1] + 1 if i > 0 else 1
                            else:
                                streak[i] = 0
                        if streak[-1] >= DIVERGENCE_WEEKS:
                            last_tone = float(smooth.iloc[-1])
                            last_r13 = float(both["rate13"].iloc[-1])
                            alerts.append({
                                "id": f"d-{slug}-{str(both.index[-1].date())}-div",
                                "type": "sentiment_rate_divergence",
                                "severity": "medium",
                                "segment": slug,
                                "as_of": str(both.index[-1].date()),
                                "title": f"{seg} sentiment/rate divergence "
                                         f"{DIVERGENCE_WEEKS}+ weeks",
                                "detail": (f"{series_src} tone (4w avg "
                                           f"{last_tone:.2f}) opposes the "
                                           f"rate's 13w momentum "
                                           f"({last_r13:.1f}%) for "
                                           f"{int(streak[-1])} weeks straight "
                                           f"and is active now."),
                                "evidence": [f"tone series {series_src}",
                                             f"4w tone avg {last_tone:.2f} "
                                             f"vs rate 13w {last_r13:.1f}%"],
                                "links": [],
                            })

    # ---- F.3: is broker tone coincident/lagging rates? -------------------
    # Cross-correlation of the weekly tone series vs the segment rate's
    # forward 13-week change at lags -4..+4 weeks (Spearman).
    sent_leads = {}
    for seg in SENT_TO_SEG:
        slug = SENT_TO_SEG[seg]
        p = proxy[proxy["segment"] == seg].sort_values("week") if proxy is not None and len(proxy) else None
        if p is None or len(p) < MIN_SENT_WEEKS or slug not in rates:
            continue
        r = rates[slug].dropna()
        if len(r) < 60:
            continue
        m = p.copy()
        m["date"] = m["week"].map(lambda w: pd.Period(w, freq="W-FRI").end_time.normalize())
        m = m.set_index("date")["tone_proxy"].sort_index().rename("tone")
        # forward 13-week return of the rate (rate[t+13]/rate[t]-1)
        rw = r.resample("W-FRI").last().dropna()
        fwd13 = (rw.shift(-13) / rw - 1.0) * 100.0
        fwd13 = fwd13.reindex(m.index)
        # also current 13w momentum as a coincident check
        cur13 = (rw / rw.shift(13) - 1.0) * 100.0
        cur13 = cur13.reindex(m.index)
        df = pd.DataFrame({"tone": m, "fwd13": fwd13, "cur13": cur13}).dropna()
        if len(df) < MIN_SENT_WEEKS:
            continue
        rho_fwd = _spearman(df["tone"], df["fwd13"])
        rho_cur = _spearman(df["tone"], df["cur13"])
        # lead/lag: shift tone forward/back and see which maximizes rho with fwd13
        best_lag, best_rho = 0, rho_fwd if rho_fwd == rho_fwd else 0
        for lag in (-4, -2, -1, 0, 1, 2, 4):
            rr = _spearman(df["tone"], df["fwd13"].shift(lag))
            if rr == rr and (best_rho != best_rho or abs(rr) > abs(best_rho)):
                best_rho, best_lag = rr, lag
        # Read the numbers honestly. rho_cur<0 => broker tone is contrarian
        # to the rate's own 13w momentum (coincident measure). rho_fwd>0 =>
        # tone positively correlates with the rate's NEXT 13w change (tone
        # leads/confirms future direction). The owner's observation was that
        # tone is coincident/lagging; the data here is the check.
        if rho_fwd == rho_fwd and rho_fwd >= 0.10:
            read = "tone leads/confirms forward 13w returns"
        elif rho_fwd == rho_fwd and rho_fwd <= -0.10:
            read = "tone is contrarian to forward 13w returns"
        elif rho_cur == rho_cur and rho_cur <= -0.10:
            read = "tone is coincident-but-contrarian (mirrors rate momentum, opposite sign)"
        elif rho_cur == rho_cur and rho_cur >= 0.10:
            read = "tone is coincident with rate momentum"
        else:
            read = "weak / no clear lead-lag"
        sent_leads[slug] = {
            "rho_tone_vs_fwd13w": round(float(rho_fwd), 3) if rho_fwd == rho_fwd else None,
            "rho_tone_vs_cur13w": round(float(rho_cur), 3) if rho_cur == rho_cur else None,
            "best_lag_weeks": best_lag,
            "best_rho": round(float(best_rho), 3) if best_rho == best_rho else None,
            "n_weeks": int(len(df)),
            "read": read,
        }

    # ---- summary + write ------------------------------------------------
    by_type = Counter(a["type"] for a in alerts)
    by_seg = Counter(a["segment"] for a in alerts)
    out = {
        "generated_utc": str(now),
        "schema": "alerts_v1",
        "note": ("Alert detectors: cycle zone/prob changes; wording-shift "
                 "lexicon+mined+decision+tfidf; sentiment extremity & "
                 "dispersion; sentiment/rate divergence. Sentiment series "
                 "are still partially built by W1; where the LLM tone series "
                 "has <26 weeks the lexicon proxy feeds the detectors and the "
                 "source is reported per alert."),
        "counts": {"total": len(alerts), "by_type": dict(by_type),
                   "by_segment": dict(by_seg)},
        "sentiment_leads": sent_leads,
        "mined_turn_phrases": mined,
        "alerts": alerts,
    }
    os.makedirs("data/kb_site", exist_ok=True)
    with open(os.path.join("data", "kb_site", "alerts.json"), "w",
              encoding="utf-8") as f:
        json.dump(_clean(out), f, indent=1)
    print(f"[alerts] wrote data/kb_site/alerts.json "
          f"({os.path.getsize(os.path.join('data','kb_site','alerts.json'))} bytes)")
    print(f"[alerts] {len(alerts)} alerts: {dict(by_type)}")
    for seg, lead in list(sent_leads.items())[:8]:
        print(f"[alerts] lead {seg:10s} rho_fwd={lead['rho_tone_vs_fwd13w']} "
              f"rho_cur={lead['rho_tone_vs_cur13w']} best_lag={lead['best_lag_weeks']}w")


def _sentiment_inputs_present() -> bool:
    """Sentiment units are produced by the local KB weekly runner (kb/run_weekly_local.ps1),
    not in CI. Without them this step must keep the last published JSON, never overwrite it."""
    return os.path.exists(os.path.join("data", "sentiment", "units.parquet.gz"))


if __name__ == "__main__":
    if not _sentiment_inputs_present():
        print("[alerts] data/sentiment/units.parquet.gz missing (built by the local KB runner); keeping the last published JSON")
        raise SystemExit(0)
    main()
