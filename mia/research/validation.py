"""Out-of-sample validation tools for strategy and signal research.

Ported in spirit from López de Prado (purged cross-validation, triple-barrier labels), Bailey and
López de Prado (probabilistic and deflated Sharpe), and the qlib-style rank IC. Everything is pure
numpy/scipy. Each function states the assumption it relies on so a caller can check it applies.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import stats as sps

EULER_GAMMA = 0.5772156649015329


def purged_walk_forward(
    n: int, n_splits: int, horizon: int, min_train: int = 252
) -> list[tuple[NDArray[np.int64], NDArray[np.int64]]]:
    """Expanding-window folds. Training ends `horizon` bars before each test block starts.

    `horizon` is the label look-ahead in bars. Without the purge, a training label can overlap
    the test window and leak the answer.
    """
    if n_splits < 1 or horizon < 0 or min_train < 1:
        raise ValueError("n_splits >= 1, horizon >= 0 and min_train >= 1 are required")
    span = n - min_train
    if span < n_splits:
        raise ValueError(f"need at least {min_train + n_splits} bars for {n_splits} folds")
    size = span // n_splits
    folds = []
    for k in range(n_splits):
        start = min_train + k * size
        stop = n if k == n_splits - 1 else start + size
        train_end = start - horizon
        if train_end < 1:
            continue
        folds.append((np.arange(0, train_end), np.arange(start, stop)))
    return folds


def purged_kfold(
    n: int, k: int, horizon: int, embargo: int = 0
) -> list[tuple[NDArray[np.int64], NDArray[np.int64]]]:
    """Contiguous k-fold with a purge before each test block and an embargo after it.

    Training rows within `horizon` bars before a test block are dropped because their labels reach
    into it. Rows within `embargo` bars after it are dropped to stop serial correlation leaking
    back.
    """
    if k < 2 or horizon < 0 or embargo < 0:
        raise ValueError("k >= 2 and non-negative horizon and embargo are required")
    if n < k:
        raise ValueError("fewer rows than folds")
    edges = np.linspace(0, n, k + 1).astype(int)
    indices = np.arange(n)
    folds = []
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        test = indices[a:b]
        drop = (indices >= a - horizon) & (indices < b + embargo)
        train = indices[~drop]
        if train.size:
            folds.append((train, test))
    return folds


def _moments(returns: NDArray[np.float64]) -> tuple[float, float, float, int]:
    r = np.asarray(returns, dtype=float)
    r = r[~np.isnan(r)]
    n = r.size
    if n < 4:
        raise ValueError("need at least four observations")
    sd = float(r.std(ddof=1))
    sr = float(r.mean()) / sd if sd > 0 else 0.0
    skew = float(sps.skew(r, bias=False)) if sd > 0 else 0.0
    kurt = float(sps.kurtosis(r, fisher=False, bias=False)) if sd > 0 else 3.0
    return sr, skew, kurt, n


def probabilistic_sharpe(
    returns: NDArray[np.float64], benchmark_sr: float = 0.0
) -> dict[str, float]:
    """Probability the true per-period Sharpe exceeds `benchmark_sr`.

    Adjusts for skew and kurtosis of the returns (Bailey and López de Prado, 2012).
    """
    sr, skew, kurt, n = _moments(returns)
    denom_sq = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    if denom_sq <= 0:
        return {"probability": float("nan"), "z": float("nan"), "sharpe": sr, "n": n}
    z = (sr - benchmark_sr) * math.sqrt(n - 1) / math.sqrt(denom_sq)
    return {"probability": float(sps.norm.cdf(z)), "z": float(z), "sharpe": sr, "n": n}


def expected_max_sharpe(n_trials: int, sharpe_variance: float) -> float:
    """Expected best Sharpe from `n_trials` independent trials with no real edge."""
    if n_trials < 1:
        raise ValueError("n_trials must be at least 1")
    if n_trials == 1:
        return 0.0
    base = (1.0 - EULER_GAMMA) * sps.norm.ppf(1.0 - 1.0 / n_trials)
    tail = EULER_GAMMA * sps.norm.ppf(1.0 - 1.0 / (n_trials * math.e))
    return float(math.sqrt(max(sharpe_variance, 0.0)) * (base + tail))


def deflated_sharpe(
    returns: NDArray[np.float64], trial_sharpes: list[float] | NDArray[np.float64]
) -> dict[str, float]:
    """Probability that the chosen strategy's Sharpe beats the best of `len(trial_sharpes)` lucky
    trials. Pass the per-period Sharpe of every configuration tried, including the chosen one.
    """
    trials = np.asarray(trial_sharpes, dtype=float)
    trials = trials[~np.isnan(trials)]
    if trials.size == 0:
        raise ValueError("trial_sharpes must not be empty")
    variance = float(trials.var(ddof=1)) if trials.size > 1 else 0.0
    benchmark = expected_max_sharpe(int(trials.size), variance)
    out = probabilistic_sharpe(returns, benchmark_sr=benchmark)
    out["benchmark_sharpe"] = benchmark
    out["n_trials"] = int(trials.size)
    return out


def triple_barrier(
    close: NDArray[np.float64],
    vol: NDArray[np.float64],
    up_mult: float = 2.0,
    down_mult: float = 2.0,
    max_hold: int = 10,
) -> dict[str, NDArray[Any]]:
    """Label each bar by the first barrier its future closes touch.

    Barriers sit at close * (1 + up_mult * vol) and close * (1 - down_mult * vol), where `vol` is a
    per-bar volatility fraction known at the label date. Labels: +1 upper hit, -1 lower hit, 0 for
    timeout after `max_hold` bars. Bars without a volatility estimate are left as NaN labels.
    """
    close = np.asarray(close, dtype=float)
    vol = np.asarray(vol, dtype=float)
    if close.shape != vol.shape or close.ndim != 1:
        raise ValueError("close and vol must be one-dimensional and the same length")
    if max_hold < 1 or up_mult <= 0 or down_mult <= 0:
        raise ValueError("max_hold must be positive and barrier multiples must be positive")
    n = close.size
    label = np.full(n, np.nan)
    exit_index = np.full(n, -1, dtype=np.int64)
    for t in range(n):
        if not np.isfinite(vol[t]) or vol[t] <= 0 or t + 1 >= n:
            continue
        upper = close[t] * (1.0 + up_mult * vol[t])
        lower = close[t] * (1.0 - down_mult * vol[t])
        last = min(n - 1, t + max_hold)
        label[t] = 0.0
        exit_index[t] = last
        for j in range(t + 1, last + 1):
            if close[j] >= upper:
                label[t], exit_index[t] = 1.0, j
                break
            if close[j] <= lower:
                label[t], exit_index[t] = -1.0, j
                break
    return {"label": label, "exit_index": exit_index}


def rank_ic(
    signal: NDArray[np.float64], forward: NDArray[np.float64], min_names: int = 5
) -> dict[str, float | int | None]:
    """Cross-sectional Spearman IC per date (rows = dates, columns = assets), summarised.

    Reports the mean IC, its information ratio (mean over standard deviation), and a t-statistic.
    Dates with fewer than `min_names` usable pairs are skipped.
    """
    s = np.asarray(signal, dtype=float)
    f = np.asarray(forward, dtype=float)
    if s.shape != f.shape or s.ndim != 2:
        raise ValueError("signal and forward must be 2-D and the same shape")
    ics = []
    for row_s, row_f in zip(s, f, strict=True):
        ok = np.isfinite(row_s) & np.isfinite(row_f)
        if ok.sum() < min_names:
            continue
        rho = sps.spearmanr(row_s[ok], row_f[ok]).statistic
        if np.isfinite(rho):
            ics.append(float(rho))
    if len(ics) < 2:
        return {"mean_ic": None, "ic_ir": None, "t_stat": None, "dates": len(ics)}
    arr = np.asarray(ics)
    sd = float(arr.std(ddof=1))
    mean = float(arr.mean())
    return {
        "mean_ic": mean,
        "ic_ir": mean / sd if sd > 0 else None,
        "t_stat": mean / (sd / math.sqrt(arr.size)) if sd > 0 else None,
        "dates": int(arr.size),
    }


def downside_ratios(
    returns: NDArray[np.float64], periods_per_year: int = 252
) -> dict[str, float | None]:
    """Sortino (mean over downside deviation) and Calmar (CAGR over max drawdown), annualised."""
    r = np.asarray(returns, dtype=float)
    if r.size < 2:
        return {"sortino": None, "calmar": None}
    downside = np.minimum(r, 0.0)
    dd = float(np.sqrt(np.mean(downside**2)))
    sortino = float(r.mean()) / dd * math.sqrt(periods_per_year) if dd > 0 else None
    curve = np.cumprod(1.0 + r)
    peak = np.maximum.accumulate(np.concatenate([[1.0], curve]))
    max_dd = float((np.concatenate([[1.0], curve]) / peak - 1.0).min())
    years = r.size / periods_per_year
    cagr = float(curve[-1] ** (1.0 / years) - 1.0) if curve[-1] > 0 else -1.0
    calmar = cagr / abs(max_dd) if max_dd < 0 else None
    return {"sortino": sortino, "calmar": calmar}
