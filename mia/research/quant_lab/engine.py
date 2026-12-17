"""Purged walk-forward daily engine for the Quant Research Lab.

Model: ridge regression on causal, trailing-z-scored features, predicting the next-day return.
The position is long (1) when the prediction is positive and the turbulence filter is quiet,
otherwise flat. A position change pays a Roll-spread cost plus a fixed bps cost.

Validation discipline:
- Each refit trains only on bars whose label (next-day return) is fully known before the test
  bar; a purge gap removes the boundary bars.
- Costs and the sign rule are fixed inputs, not fitted.
- DSR and RAS are computed over every configuration tried in the search, so the chosen spec is
  charged for the search that produced it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray
from scipy import stats
from sklearn.ensemble import HistGradientBoostingRegressor

from mia.research.quant_lab.features import _rolling, build, matrix, zscore_causal
from mia.research.quant_lab.turbulence import turbulence, turbulent_flag

FloatArray = NDArray[np.float64]
TRADING_DAYS = 252
PURGE = 1  # bars between the last training label and the test bar


@dataclass(frozen=True)
class Spec:
    model: str = "ridge"  # "ridge" | "hgb" | "trend200"
    alpha: float = 10.0  # ridge penalty on z-scored features
    cost_bps: float = 1.0  # per unit of position change, on top of the spread
    # Full quoted spread as a fraction of price. None means estimate it with Roll (diagnostic only:
    # daily closes carry contract-roll jumps that bias the serial covariance).
    spread_frac: float | None = None
    turbulence_filter: bool = True
    min_train: int = 252

    def key(self) -> str:
        if self.model == "ridge":
            tag = f"ridge(a={self.alpha:g})"
        else:
            tag = self.model
        return f"{tag},cost={self.cost_bps:g}bp,turb={int(self.turbulence_filter)}"


@dataclass
class Result:
    spec: Spec
    dates: NDArray[np.object_]
    position: FloatArray
    net_return: FloatArray
    prediction: FloatArray
    stats: dict[str, float | None] = field(default_factory=dict)


def roll_spread(close: FloatArray) -> float:
    """Roll (1984) effective spread, a fraction of price, from serial covariance of price changes.

    Spread = 2 * sqrt(-cov(dp_t, dp_{t-1})) when the covariance is negative, else 0.
    """
    dp = np.diff(close)
    if len(dp) < 3:
        return 0.0
    c = np.cov(dp[1:], dp[:-1])[0, 1]
    if c >= 0:
        return 0.0
    return float(2.0 * math.sqrt(-c) / np.mean(close))


def _ridge_fit(x: FloatArray, y: FloatArray, alpha: float) -> FloatArray:
    """Closed-form ridge with an unpenalised intercept, returned as (intercept, weights)."""
    xm = x.mean(axis=0)
    ym = y.mean()
    xc = x - xm
    yc = y - ym
    k = x.shape[1]
    w = np.linalg.solve(xc.T @ xc + alpha * np.eye(k), xc.T @ yc)
    return np.concatenate([[ym - xm @ w], w])


def run(
    close: FloatArray,
    open_: FloatArray,
    high: FloatArray,
    low: FloatArray,
    spec: Spec,
    refit_every: int = TRADING_DAYS,
) -> FloatArray:
    """Net daily strategy returns for one spec. Length n; the first bars are flat."""
    n = len(close)
    feats = build(open_, high, low, close)
    X, _ = matrix(feats)
    Z = zscore_causal(X, lookback=TRADING_DAYS)
    ret_next = np.concatenate([close[1:] / close[:-1] - 1.0, [np.nan]])
    turb = turbulence(np.concatenate([[0.0], np.diff(np.log(close))]), lookback=TRADING_DAYS)
    flag = turbulent_flag(turb, lookback=TRADING_DAYS)
    spread = spec.spread_frac if spec.spread_frac is not None else roll_spread(close)

    pred = np.full(n, np.nan)
    if spec.model == "trend200":
        # Causal, unfitted trend rule: close relative to its 200-day average.
        pred = close / _rolling(close, 200, "mean") - 1.0
    else:
        coef = None
        model = None
        for t in range(n):
            if t % refit_every == 0:
                # Bar s has label ret_next[s], known at s+1. Keep only s <= t-1-PURGE.
                last = t - 1 - PURGE
                coef, model = None, None
                if last < spec.min_train:
                    continue
                idx = np.arange(0, last + 1)
                lab = np.isfinite(ret_next[idx])
                if spec.model == "hgb":
                    # Trees handle NaN natively; keep every bar with a known label.
                    keep = lab & np.any(np.isfinite(Z[idx]), axis=1)
                    if keep.sum() < spec.min_train:
                        continue
                    model = HistGradientBoostingRegressor(
                        max_depth=3,
                        max_iter=200,
                        learning_rate=0.05,
                        l2_regularization=1.0,
                        min_samples_leaf=50,
                        random_state=0,
                    ).fit(Z[idx][keep], ret_next[idx][keep])
                else:
                    keep = lab & np.all(np.isfinite(Z[idx]), axis=1)
                    if keep.sum() < spec.min_train:
                        continue
                    coef = _ridge_fit(Z[idx][keep], ret_next[idx][keep], spec.alpha)
            if not np.all(np.isfinite(Z[t])):
                continue
            if spec.model == "hgb":
                if model is not None:
                    pred[t] = model.predict(Z[t : t + 1])[0]
            elif coef is not None:
                pred[t] = coef[0] + Z[t] @ coef[1:]

    position = np.zeros(n)
    for t in range(n):
        if not np.isfinite(pred[t]):
            continue
        long = pred[t] > 0
        if spec.turbulence_filter and flag[t]:
            long = False
        position[t] = 1.0 if long else 0.0

    # The position decided from bar t (data through t close) earns the t -> t+1 return.
    change = np.abs(np.diff(np.concatenate([[0.0], position])))
    cost = change * (spread / 2.0 + spec.cost_bps / 1e4)
    net = position * np.nan_to_num(ret_next, nan=0.0) - cost
    return np.column_stack([net, pred, position])


def _sharpe(r: FloatArray) -> float:
    sd = r.std(ddof=1)
    return float(r.mean() / sd * math.sqrt(TRADING_DAYS)) if sd > 0 else 0.0


def block_summary(net: FloatArray, position: FloatArray) -> dict[str, float | None]:
    if net.size < 2:
        return {"days": int(net.size)}
    eq = np.cumprod(1.0 + net)
    years = net.size / TRADING_DAYS
    curve = np.concatenate([[1.0], eq])
    dd = float((curve / np.maximum.accumulate(curve) - 1.0).min())
    cagr = float(eq[-1] ** (1.0 / years) - 1.0) if eq[-1] > 0 else -1.0
    return {
        "days": int(net.size),
        "total_return": float(eq[-1] - 1.0),
        "cagr": cagr,
        "sharpe": _sharpe(net),
        "max_drawdown": dd,
        "exposure": float(position.mean()),
        "volatility": float(net.std(ddof=1) * math.sqrt(TRADING_DAYS)),
    }


def _moments(r: FloatArray) -> tuple[float, float, float]:
    return float(stats.skew(r)), float(stats.kurtosis(r, fisher=False)), float(r.size)


def ras_sharpe(
    observed_sr_per_period: float,
    complexity: float,
    n_periods: int,
    n_strategies: int,
    delta: float = 0.05,
) -> float:
    """Rademacher Anti-Serum lower bound on the per-period Sharpe (ML4T, Chapter 16 §16.7).

    theta >= theta_hat - 2 R_hat - 3 sqrt(2 log(2/delta) / T) - sqrt(2 log(2N/delta) / T)
    """
    t = float(n_periods)
    penalty = (
        2.0 * complexity
        + 3.0 * math.sqrt(2.0 * math.log(2.0 / delta) / t)
        + math.sqrt(2.0 * math.log(2.0 * n_strategies / delta) / t)
    )
    return observed_sr_per_period - penalty


def rademacher(matrix_: FloatArray, n_sims: int = 2000, seed: int = 0) -> float:
    """Empirical Rademacher complexity of a T x N matrix of candidate return paths.

    E_eps [ max_n (eps . x_n) / T ], with each column first scaled to Euclidean norm sqrt(T) so the
    estimate is comparable across candidates.
    """
    x = np.asarray(matrix_, dtype=float)
    t, n = x.shape
    norms = np.linalg.norm(x, axis=0)
    x = x * (math.sqrt(t) / np.maximum(norms, 1e-12))
    rng = np.random.default_rng(seed)
    eps = rng.choice([-1.0, 1.0], size=(n_sims, t))
    return float(np.mean(np.max(eps @ x, axis=1)) / t)
