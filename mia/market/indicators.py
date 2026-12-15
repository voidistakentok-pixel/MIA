"""Technical indicators over one daily price series. Pure functions on numpy arrays.

Every function returns an array the same length as its input. Positions before the indicator has
enough history are NaN, so a caller can never read a value that used future bars. Wilder
smoothing (RSI, ATR) seeds with a simple average of the first window, as in Wilder's originals.
"""

from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

TRADING_DAYS = 252


def _series(x: object, name: str = "series") -> np.ndarray:
    a = np.asarray(x, dtype=float)
    if a.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional")
    if not np.all(np.isfinite(a)):
        raise ValueError(f"{name} must be finite")
    return a


def _window(n: int) -> int:
    if n < 1:
        raise ValueError("window must be at least 1")
    return n


def sma(x: object, n: int) -> np.ndarray:
    a = _series(x)
    n = _window(n)
    out = np.full(a.shape, np.nan)
    if len(a) >= n:
        out[n - 1 :] = sliding_window_view(a, n).mean(axis=1)
    return out


def ema(x: object, n: int) -> np.ndarray:
    """Exponential average with alpha = 2 / (n + 1), seeded by the first n-bar simple average."""
    a = _series(x)
    n = _window(n)
    out = np.full(a.shape, np.nan)
    if len(a) < n:
        return out
    alpha = 2.0 / (n + 1)
    out[n - 1] = a[:n].mean()
    for i in range(n, len(a)):
        out[i] = alpha * a[i] + (1 - alpha) * out[i - 1]
    return out


def rsi(close: object, n: int = 14) -> np.ndarray:
    """Wilder's relative strength index on 0..100. Flat windows read 50."""
    c = _series(close, "close")
    n = _window(n)
    out = np.full(c.shape, np.nan)
    if len(c) <= n:
        return out
    delta = np.diff(c)
    gains = np.maximum(delta, 0.0)
    losses = np.maximum(-delta, 0.0)
    avg_gain = gains[:n].mean()
    avg_loss = losses[:n].mean()
    out[n] = _rsi_value(avg_gain, avg_loss)
    for i in range(n, len(delta)):
        avg_gain = (avg_gain * (n - 1) + gains[i]) / n
        avg_loss = (avg_loss * (n - 1) + losses[i]) / n
        out[i + 1] = _rsi_value(avg_gain, avg_loss)
    return out


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    if avg_gain == 0.0 and avg_loss == 0.0:
        return 50.0
    if avg_loss == 0.0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


def macd(close: object, fast: int = 12, slow: int = 26, signal: int = 9) -> dict[str, np.ndarray]:
    """MACD line (fast minus slow EMA), its signal EMA and the histogram between them."""
    c = _series(close, "close")
    if fast >= slow:
        raise ValueError("fast window must be shorter than slow window")
    line = ema(c, fast) - ema(c, slow)
    sig = np.full(c.shape, np.nan)
    start = slow - 1
    if len(c) > start:
        sig[start:] = ema(line[start:], signal)
    return {"macd": line, "signal": sig, "histogram": line - sig}


def bollinger(close: object, n: int = 20, k: float = 2.0) -> dict[str, np.ndarray]:
    """Middle band is the n-bar mean; bands sit k population standard deviations either side."""
    c = _series(close, "close")
    n = _window(n)
    mid = np.full(c.shape, np.nan)
    sd = np.full(c.shape, np.nan)
    if len(c) >= n:
        windows = sliding_window_view(c, n)
        mid[n - 1 :] = windows.mean(axis=1)
        sd[n - 1 :] = windows.std(axis=1)
    return {"middle": mid, "upper": mid + k * sd, "lower": mid - k * sd}


def atr(high: object, low: object, close: object, n: int = 14) -> np.ndarray:
    """Average true range with Wilder smoothing, seeded by the mean of the first n ranges."""
    h = _series(high, "high")
    lo = _series(low, "low")
    c = _series(close, "close")
    if not (len(h) == len(lo) == len(c)):
        raise ValueError("high, low and close must have the same length")
    n = _window(n)
    out = np.full(c.shape, np.nan)
    if len(c) < n:
        return out
    prev = np.concatenate([[c[0]], c[:-1]])
    true_range = np.maximum.reduce([h - lo, np.abs(h - prev), np.abs(lo - prev)])
    true_range[0] = h[0] - lo[0]
    value = true_range[:n].mean()
    out[n - 1] = value
    for i in range(n, len(c)):
        value = (value * (n - 1) + true_range[i]) / n
        out[i] = value
    return out


def historical_volatility(close: object, n: int = 20) -> np.ndarray:
    """Annualised sample standard deviation of the last n log returns."""
    c = _series(close, "close")
    if np.any(c <= 0):
        raise ValueError("close must be positive for log returns")
    n = _window(n)
    out = np.full(c.shape, np.nan)
    if len(c) <= n:
        return out
    returns = np.diff(np.log(c))
    windows = sliding_window_view(returns, n)
    out[n:] = windows.std(axis=1, ddof=1) * np.sqrt(TRADING_DAYS)
    return out


def rolling_vwap(
    high: object, low: object, close: object, volume: object, n: int = 20
) -> np.ndarray:
    """Volume-weighted typical price over the last n bars. NaN where the window has no volume."""
    h = _series(high, "high")
    lo = _series(low, "low")
    c = _series(close, "close")
    v = _series(volume, "volume")
    if np.any(v < 0):
        raise ValueError("volume must not be negative")
    if not (len(h) == len(lo) == len(c) == len(v)):
        raise ValueError("high, low, close and volume must have the same length")
    n = _window(n)
    out = np.full(c.shape, np.nan)
    if len(c) < n:
        return out
    typical_value = (h + lo + c) / 3.0 * v
    num = sliding_window_view(typical_value, n).sum(axis=1)
    den = sliding_window_view(v, n).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        out[n - 1 :] = np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)
    return out
