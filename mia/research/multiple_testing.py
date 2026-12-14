"""Multiple-testing control. Every scan reports how many tests it ran and corrects for them."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray


def _as_array(p: list[float] | NDArray[np.float64]) -> NDArray[np.float64]:
    arr = np.asarray(p, dtype=float)
    if arr.ndim != 1:
        raise ValueError("p-values must be one-dimensional")
    if np.any((arr < 0) | (arr > 1)) and not np.all(np.isnan(arr[(arr < 0) | (arr > 1)])):
        raise ValueError("p-values must lie in [0, 1]")
    return arr


def benjamini_hochberg(p: list[float] | NDArray[np.float64]) -> NDArray[np.float64]:
    """BH q-values. NaN p-values stay NaN and do not count toward the family size."""
    arr = _as_array(p)
    out = np.full_like(arr, np.nan)
    valid = np.flatnonzero(~np.isnan(arr))
    if valid.size == 0:
        return out
    m = valid.size
    order = valid[np.argsort(arr[valid])]
    ranked = arr[order] * m / np.arange(1, m + 1)
    # Enforce monotonicity from the largest p-value down.
    q = np.minimum.accumulate(ranked[::-1])[::-1]
    out[order] = np.clip(q, 0, 1)
    return out


def holm(p: list[float] | NDArray[np.float64]) -> NDArray[np.float64]:
    """Holm step-down adjusted p-values (family-wise error control)."""
    arr = _as_array(p)
    out = np.full_like(arr, np.nan)
    valid = np.flatnonzero(~np.isnan(arr))
    if valid.size == 0:
        return out
    m = valid.size
    order = valid[np.argsort(arr[valid])]
    scaled = arr[order] * (m - np.arange(m))
    adj = np.maximum.accumulate(scaled)
    out[order] = np.clip(adj, 0, 1)
    return out


def bonferroni(p: list[float] | NDArray[np.float64]) -> NDArray[np.float64]:
    arr = _as_array(p)
    m = int(np.sum(~np.isnan(arr)))
    return np.clip(arr * max(m, 1), 0, 1)
