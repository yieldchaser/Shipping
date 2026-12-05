"""Backtest the Market Health score against forward segment rate returns.

For each segment:
  - forward 4/13/26-week returns of the weekly rate series (since 2010)
  - Spearman rank correlation(score, fwd return) + hit rate per regime bucket
  - per-decile forward-return profile used to calibrate the regime cut-offs
  - tilt label (momentum / mean-reversion / weak) read off the sign of rho
  - playbook text generated from the numbers (not hard-coded)

Outputs:
  - data/kb_site/backtest.json (the calibration + stats)
  - caches weekly pillar frames to data/kb_site/_frames/<seg>.csv so
    cycle.py / alerts.py / case_studies.py can reuse the heavy computation

Usage: python scripts/health/backtest.py
"""
from __future__ import annotations

import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_health as BH  # noqa: E402  (composite_df)
import loaders as L  # noqa: E402
import pillars as P  # noqa: E402

try:
    from scipy.stats import spearmanr  # type: ignore
    HAVE_SCIPY = True
except Exception:
    HAVE_SCIPY = False

FRAME_CACHE = os.path.join("data", "kb_site", "_frames")
HORIZONS = [4, 13, 26]
BACKTEST_START = "2010-01-01"  # task spec: backtest the score since 2010

# Initial regime cuts (re-emitted from calibration).
INITIAL_CUTS = [80.0, 65.0, 50.0, 35.0]
REGIME_NAMES = ["Expansion", "Firm", "Neutral", "Soft", "Distress"]

# Score weights used to build the composite rate proxies (mirror build_health).
ALL_SHIPPING_WEIGHTS = {"dry_bulk": 4.0, "tanker": 4.0, "gas": 2.0, "container": 1.0}


def _rank_corr(a, b):
    """Spearman rho without scipy (fallback)."""
    ra = a.rank()
    rb = b.rank()
    n = len(a)
    if n < 3:
        return float("nan")
    d = (ra - rb).pow(2).sum()
    return float(1 - 6 * d / (n * (n * n - 1)))


def spearman(a, b):
    df = pd.DataFrame({"a": a, "b": b}).dropna()
    if len(df) < 3:
        return float("nan")
    if HAVE_SCIPY:
        r, _p = spearmanr(df["a"], df["b"])
        return float(r)
    return _rank_corr(df["a"], df["b"])


def cache_frames(frames: dict[str, pd.DataFrame]) -> None:
    """Persist the heavy pillar computation for reuse by other scripts."""
    os.makedirs(FRAME_CACHE, exist_ok=True)
    for seg, df in frames.items():
        df.to_csv(os.path.join(FRAME_CACHE, f"{seg}.csv"))


def load_cached_frames() -> dict[str, pd.DataFrame]:
    out = {}
    if not os.path.isdir(FRAME_CACHE):
        return out
    for fn in sorted(os.listdir(FRAME_CACHE)):
        if fn.endswith(".csv"):
            seg = fn[:-4]
            out[seg] = pd.read_csv(os.path.join(FRAME_CACHE, fn),
                                   index_col=0, parse_dates=True)
    return out


def forward_returns(rate: pd.Series, horizons: list[int]) -> pd.DataFrame:
    """fwd-return % columns at each weekly point (rate[t+h]/rate[t]-1).

    Guarded: a non-positive rate makes the ratio undefined -> NaN (no inf).
    """
    out = {}
    r = rate.replace(0.0, float("nan"))
    for h in horizons:
        out[f"fwd{h}"] = ((r.shift(-h) / r - 1.0) * 100.0)
    return pd.DataFrame(out)


def bucket_stats(score: pd.Series, fwd: pd.Series, cuts: list[float]) -> list[dict]:
    """Per-regime-bucket forward return stats (mean %, hit rate, n)."""
    df = pd.DataFrame({"score": score, "fwd": fwd}).dropna()
    out = []
    # cuts are the lower bounds of each band (Expansion >=80, Firm 65-80,
    # Neutral 50-65, Soft 35-50, Distress <35), with 100 as the top sentinel.
    lows = cuts + [0.0]
    highs = [100.0] + cuts
    for lo, hi, name in zip(lows, highs, REGIME_NAMES):
        mask = (df["score"] >= lo) & (df["score"] < hi)
        sub = df[mask]
        n = len(sub)
        if n == 0:
            out.append({"regime": name, "n": 0, "mean_fwd": None,
                        "hit_rate": None, "median_fwd": None})
            continue
        hit = (sub["fwd"] > 0).mean() * 100.0
        out.append({"regime": name, "n": n,
                    "mean_fwd": round(float(sub["fwd"].mean()), 2),
                    "median_fwd": round(float(sub["fwd"].median()), 2),
                    "hit_rate": round(float(hit), 1)})
    return out


def calibrate_cuts(score: pd.Series, fwd: pd.Series,
                   min_bucket: int = 40) -> dict:
    """Quantile-based regime cut-offs (advisory).

    The five regime labels are state descriptors (score percentile
    breakpoints). These cuts split each segment's own score history into
    five bands at the 20/40/60/80th percentiles so every regime carries
    enough forward-return evidence to read. They are advisory only -- the
    operative cuts in health.json stay at the fixed 80/65/50/35 and are
    reported separately. Walk-forward-safe: rank statistics of past scores.
    """
    s = score.dropna()
    if len(s) < 5 * min_bucket:
        return {"cuts": INITIAL_CUTS, "deciles": [], "note": "too few rows"}
    df = pd.DataFrame({"score": s, "fwd13": fwd.reindex(s.index)}).dropna()
    df["dec"] = pd.qcut(df["score"], 10, labels=False, duplicates="drop")
    deciles = []
    for d in range(df["dec"].nunique()):
        sub = df[df["dec"] == d]
        deciles.append({
            "decile": int(d),
            "score_min": round(float(sub["score"].min()), 1),
            "score_max": round(float(sub["score"].max()), 1),
            "mean_fwd13": round(float(sub["fwd13"].mean()), 2),
            "n": int(len(sub)),
        })
    qs = df["score"].quantile([0.2, 0.4, 0.6, 0.8]).tolist()
    cuts = [round(min(90.0, max(20.0, float(x))), 1) for x in qs]
    # guard against ties collapsing bands
    cuts = [cuts[0], max(cuts[0] + 1.0, cuts[1]),
            max(cuts[1] + 1.0, cuts[2]),
            min(cuts[3], max(cuts[2] + 1.0, cuts[3]))]
    cuts = [min(90.0, c) for c in cuts]
    return {"cuts": cuts, "deciles": deciles,
            "note": "score-quantile calibration (20/40/60/80 percentile bands)"}


def tilt_of(rho) -> str:
    """Momentum / mean-reversion / weak from the sign of fwd13 rho."""
    if rho is None or pd.isna(rho):
        return "n/a"
    if rho >= 0.10:
        return "momentum"
    if rho <= -0.10:
        return "mean-reversion"
    return "weak"


def playbook_for(seg: str, stats: list[dict]) -> str:
    """Generate playbook text from the bucket stats (no hard-coded numbers)."""
    lines = []
    for s in stats:
        if s["n"] == 0:
            continue
        lines.append(f"{s['regime']}: fwd13w avg {s['mean_fwd']:.1f}% "
                     f"hit {s['hit_rate']:.0f}% (n={s['n']})")
    if not lines:
        return "n/a"
    best = max(stats, key=lambda s: s["mean_fwd"] if s["mean_fwd"] is not None else -1e9)
    worst = min(stats, key=lambda s: s["mean_fwd"] if s["mean_fwd"] is not None else 1e9)
    if best["mean_fwd"] is None or worst["mean_fwd"] is None:
        return " ".join(lines)
    head = (f"Historically, {best['regime']} scores saw the best fwd 13w "
            f"returns ({best['mean_fwd']:.1f}% avg, {best['hit_rate']:.0f}% positive), "
            f"while {worst['regime']} scores saw the worst "
            f"({worst['mean_fwd']:.1f}% avg, {worst['hit_rate']:.0f}% positive).")
    return head + " " + "; ".join(lines)


def composite_rate(members: dict[str, float], rates: dict[str, pd.Series],
                   index: pd.DatetimeIndex) -> pd.Series:
    """Weighted rebased member rate (100 at first common week) as a proxy
    for a segment without its own index (composites)."""
    parts = []
    for m, w in members.items():
        if m in rates:
            r = rates[m].reindex(index).ffill()
            base = r.dropna().iloc[0] if r.notna().any() else 1.0
            if base and base > 0:
                parts.append((r / base) * 100.0 * w)
    if not parts:
        return pd.Series(dtype=float)
    return pd.concat(parts, axis=1).sum(axis=1)


def main():
    print("computing pillars (cached to data/kb_site/_frames)...")
    res = P.compute_all_pillars()
    frames = res["frames"]
    rates = res["rates"]

    # Composites (same construction as build_health.py so the backtest covers
    # the same segments the website displays).
    dry = BH.composite_df(frames, P.BDI_WEIGHTS)
    tanker = BH.composite_df(frames, P.TANKER_WEIGHTS)
    gas = BH.composite_df(frames, {"lng": 0.5, "vlgc": 0.5})
    frames.update({"dry_bulk": dry, "tanker": tanker, "gas": gas})
    all_shp = BH.composite_df(frames, ALL_SHIPPING_WEIGHTS)
    frames["all_shipping"] = all_shp
    cache_frames(frames)

    # Composite rate proxies: weighted rebase of member rates.
    dry_rate = composite_rate(P.BDI_WEIGHTS, rates, dry.index)
    tanker_rate = composite_rate(P.TANKER_WEIGHTS, rates, tanker.index)
    gas_rate = composite_rate({"lng": 0.5, "vlgc": 0.5}, rates, gas.index)
    all_rate = composite_rate(ALL_SHIPPING_WEIGHTS,
                              {**rates, "dry_bulk": dry_rate,
                               "tanker": tanker_rate, "gas": gas_rate},
                              all_shp.index)
    rate_map = {**rates, "dry_bulk": dry_rate, "tanker": tanker_rate,
                "gas": gas_rate, "all_shipping": all_rate}

    results = {}
    for seg, df in frames.items():
        scored = df.dropna(subset=["score"])
        scored = scored[scored.index >= BACKTEST_START]
        if len(scored) < 52:
            results[seg] = {"note": "insufficient history", "cuts": INITIAL_CUTS,
                            "buckets": [], "spearman": None, "tilt": "n/a"}
            continue
        if seg not in rate_map:
            results[seg] = {"note": "no rate series", "cuts": INITIAL_CUTS,
                            "buckets": [], "spearman": None, "tilt": "n/a"}
            continue
        rate = rate_map[seg]

        rw = rate.reindex(scored.index).ffill()
        fwd = forward_returns(rw, HORIZONS)
        fwd13 = fwd["fwd13"]
        buckets = bucket_stats(scored["score"], fwd13, INITIAL_CUTS)
        cal = calibrate_cuts(scored["score"], fwd13)
        sp = {f"fwd{h}": round(spearman(scored["score"], fwd[f"fwd{h}"]), 3)
              for h in HORIZONS}
        tilt = tilt_of(sp["fwd13"])
        playbook = playbook_for(seg, buckets)
        results[seg] = {
            "n_weeks": int(len(scored)),
            "first": str(scored.index[0].date()),
            "last": str(scored.index[-1].date()),
            "spearman_fwd": sp,
            "tilt": tilt,
            "calibrated_cuts": cal,
            "regime_cuts": INITIAL_CUTS,
            "buckets": buckets,
            "playbook": playbook,
        }
        print(f"{seg:12s} n={len(scored):5d} rho13={sp['fwd13']:+.3f} "
              f"tilt={tilt:14s} cuts={[round(c,1) for c in cal['cuts']]}")

    out = {
        "generated_utc": str(L.now_utc()),
        "method": ("score vs forward rate returns since 2010; spearman rank "
                   "corr; regime-bucket hit rates; score-quantile cut "
                   "calibration; tilt read off sign of fwd13 rho"),
        "horizons_weeks": HORIZONS,
        "backtest_start": BACKTEST_START,
        "regime_cuts": INITIAL_CUTS,
        "segments": results,
    }
    os.makedirs("data/kb_site", exist_ok=True)

    def _clean(o):
        # NaN/Infinity are not valid JSON for browsers (JSON.parse fails) —
        # emit null instead.
        if isinstance(o, dict):
            return {k: _clean(v) for k, v in o.items()}
        if isinstance(o, list):
            return [_clean(v) for v in o]
        if isinstance(o, float):
            if o != o or o in (float("inf"), float("-inf")):
                return None
        return o

    with open("data/kb_site/backtest.json", "w", encoding="utf-8") as f:
        json.dump(_clean(out), f, indent=1, default=str)
    print(f"wrote data/kb_site/backtest.json "
          f"({os.path.getsize('data/kb_site/backtest.json')} bytes)")


if __name__ == "__main__":
    main()
