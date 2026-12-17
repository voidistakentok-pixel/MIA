"""Turbulence index (Kritzman and Li), as used for risk gating in FinRL.

Turbulence at t is the Mahalanobis distance of today's return vector from its trailing mean,
measured against the trailing covariance. The regime flag compares it with its own history, so
it only uses past data.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]


def turbulence(returns: FloatArray, lookback: int = 252) -> FloatArray:
    """Single-asset turbulence reduces to a z-score squared against trailing variance.

    `returns` is 1-D. Entries before `lookback` bars of history are NaN.
    """
    r = np.asarray(returns, dtype=float)
    n = len(r)
    out = np.full(n, np.nan)
    for t in range(lookback, n):
        window = r[t - lookback : t]
        mu = window.mean()
        var = window.var(ddof=1)
        if var > 1e-16:
            out[t] = (r[t] - mu) ** 2 / var
    return out


def turbulent_flag(turb: FloatArray, lookback: int = 252, q: float = 0.9) -> NDArray[np.bool_]:
    """True when turbulence is above its own trailing q-quantile (causal)."""
    n = len(turb)
    flag = np.zeros(n, dtype=bool)
    for t in range(lookback, n):
        hist = turb[t - lookback : t]
        hist = hist[np.isfinite(hist)]
        if hist.size and np.isfinite(turb[t]):
            flag[t] = turb[t] > np.quantile(hist, q)
    return flag
