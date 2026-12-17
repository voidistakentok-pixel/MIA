"""Causal features for daily bars, in the spirit of qlib's Alpha158 (normalised, lookback only).

Every feature at day t uses bars up to and including t. Nothing here looks forward, so a model
trained on features at t and the return from t to t+1 cannot see its own answer.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
WINDOWS = (5, 10, 20, 60)


def _rolling(x: FloatArray, w: int, fn: str) -> FloatArray:
    """Trailing-window statistic. The first w-1 entries are NaN."""
    out = np.full(x.shape, np.nan)
    if len(x) < w:
        return out
    view = np.lib.stride_tricks.sliding_window_view(x, w)
    if fn == "mean":
        out[w - 1 :] = view.mean(axis=1)
    elif fn == "std":
        out[w - 1 :] = view.std(axis=1, ddof=1)
    elif fn == "max":
        out[w - 1 :] = view.max(axis=1)
    elif fn == "min":
        out[w - 1 :] = view.min(axis=1)
    else:
        raise ValueError(fn)
    return out


def build(
    open_: FloatArray, high: FloatArray, low: FloatArray, close: FloatArray
) -> dict[str, FloatArray]:
    """Named feature columns, one value per bar. Scale-free, so ES points and SPY dollars match."""
    n = len(close)
    prev = np.concatenate([[np.nan], close[:-1]])
    ret1 = close / prev - 1.0
    rng = np.where(close > 0, (high - low) / close, np.nan)
    body = np.where(close > 0, (close - open_) / close, np.nan)
    upper = np.where(close > 0, (high - np.maximum(open_, close)) / close, np.nan)
    lower = np.where(close > 0, (np.minimum(open_, close) - low) / close, np.nan)
    feats: dict[str, FloatArray] = {
        "ret1": ret1,
        "range": rng,
        "body": body,
        "upper_wick": upper,
        "lower_wick": lower,
    }
    for w in WINDOWS:
        ma = _rolling(close, w, "mean")
        feats[f"ma_gap_{w}"] = close / ma - 1.0
        feats[f"roc_{w}"] = close / np.concatenate([np.full(w, np.nan), close[:-w]]) - 1.0
        hi = _rolling(high, w, "max")
        lo = _rolling(low, w, "min")
        feats[f"pos_{w}"] = np.where(hi > lo, (close - lo) / (hi - lo), np.nan)
        feats[f"vol_{w}"] = _rolling(ret1, w, "std")
    # Volume-free by design: the ES and SPY sources differ in volume definition, so the model uses
    # price structure only.
    assert all(len(v) == n for v in feats.values())
    return feats


def matrix(feats: dict[str, FloatArray]) -> tuple[FloatArray, list[str]]:
    names = list(feats)
    return np.column_stack([feats[k] for k in names]), names


def zscore_causal(x: FloatArray, lookback: int = 252) -> FloatArray:
    """Each column standardised by its trailing mean and standard deviation over `lookback` bars.

    The statistics for bar t use bars t-lookback+1..t only. Bars with fewer than lookback history
    are NaN so the model never sees an unscaled value.
    """
    n, k = x.shape
    out = np.full((n, k), np.nan)
    if n < lookback:
        return out
    for j in range(k):
        col = x[:, j]
        mu = _rolling(col, lookback, "mean")
        sd = _rolling(col, lookback, "std")
        with np.errstate(invalid="ignore", divide="ignore"):
            out[:, j] = np.where(sd > 1e-12, (col - mu) / sd, np.nan)
    return out
