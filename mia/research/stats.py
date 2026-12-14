"""Statistical primitives for research: correlation, regression, mutual information, clustering.

All functions are pure (numpy/scipy in, plain Python out). Inputs with NaN are handled by
dropping incomplete rows jointly, and every result reports the ``n`` actually used.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import stats as sps
from scipy.cluster.vq import kmeans2

Array = NDArray[np.float64]


@dataclass(frozen=True)
class Correlation:
    r: float
    n: int
    p_value: float
    ci_low: float
    ci_high: float


def _joint(*arrays: Array) -> list[Array]:
    """Drop rows where any array is NaN, returning aligned float arrays."""
    stacked = np.column_stack([np.asarray(a, dtype=float) for a in arrays])
    keep = np.all(np.isfinite(stacked), axis=1)
    return [stacked[keep, i] for i in range(stacked.shape[1])]


def pearson(x: Array, y: Array, *, alpha: float = 0.05) -> Correlation:
    """Pearson correlation with a t-test p-value and a Fisher-z confidence interval."""
    xa, ya = _joint(x, y)
    n = len(xa)
    if n < 4 or np.std(xa) == 0 or np.std(ya) == 0:
        return Correlation(float("nan"), n, float("nan"), float("nan"), float("nan"))
    r = float(np.corrcoef(xa, ya)[0, 1])
    r_clip = min(max(r, -0.999999999), 0.999999999)
    t = r_clip * np.sqrt((n - 2) / (1 - r_clip**2))
    p = float(2 * sps.t.sf(abs(t), df=n - 2))
    z = np.arctanh(r_clip)
    half = sps.norm.ppf(1 - alpha / 2) / np.sqrt(n - 3)
    return Correlation(r, n, p, float(np.tanh(z - half)), float(np.tanh(z + half)))


def spearman(x: Array, y: Array) -> Correlation:
    xa, ya = _joint(x, y)
    n = len(xa)
    if n < 4 or np.std(xa) == 0 or np.std(ya) == 0:
        return Correlation(float("nan"), n, float("nan"), float("nan"), float("nan"))
    res = sps.spearmanr(xa, ya)
    return Correlation(float(res.statistic), n, float(res.pvalue), float("nan"), float("nan"))


def partial_correlation(x: Array, y: Array, controls: Array) -> Correlation:
    """Correlation of x and y after linear residualisation on ``controls`` (with intercept)."""
    c = np.asarray(controls, dtype=float)
    c = c.reshape(len(c), -1)
    xa, ya, *cols = _joint(x, y, *c.T)
    n = len(xa)
    k = len(cols) + 1
    if n - k < 4:
        return Correlation(float("nan"), n, float("nan"), float("nan"), float("nan"))
    design = np.column_stack([np.ones(n), *cols]) if cols else np.ones((n, 1))
    rx = xa - design @ np.linalg.lstsq(design, xa, rcond=None)[0]
    ry = ya - design @ np.linalg.lstsq(design, ya, rcond=None)[0]
    if np.std(rx) == 0 or np.std(ry) == 0:
        return Correlation(float("nan"), n, float("nan"), float("nan"), float("nan"))
    r = float(np.corrcoef(rx, ry)[0, 1])
    r_clip = min(max(r, -0.999999999), 0.999999999)
    dof = n - k - 2
    t = r_clip * np.sqrt(dof / (1 - r_clip**2))
    return Correlation(r, n, float(2 * sps.t.sf(abs(t), df=dof)), float("nan"), float("nan"))


@dataclass(frozen=True)
class MutualInformation:
    nats: float
    bias_corrected: float
    n: int
    bins: int
    p_value: float


def _discretise(v: Array, bins: int) -> NDArray[np.int64]:
    edges = np.quantile(v, np.linspace(0, 1, bins + 1)[1:-1])
    return np.searchsorted(edges, v, side="right")


def _mi_from_codes(a: NDArray[np.int64], b: NDArray[np.int64]) -> float:
    joint = np.zeros((a.max() + 1, b.max() + 1))
    np.add.at(joint, (a, b), 1)
    joint /= joint.sum()
    pa = joint.sum(axis=1, keepdims=True)
    pb = joint.sum(axis=0, keepdims=True)
    nz = joint > 0
    return float(np.sum(joint[nz] * np.log(joint[nz] / (pa @ pb)[nz])))


def mutual_information(
    x: Array, y: Array, *, bins: int = 4, permutations: int = 500, seed: int = 0
) -> MutualInformation:
    """Binned mutual information (nats) with a Miller-Madow style bias correction.

    The p-value comes from a permutation test that shuffles ``y``; it is the test to trust,
    since the bias-corrected statistic is only a point estimate.
    """
    xa, ya = _joint(x, y)
    n = len(xa)
    if n < 8 * bins:
        return MutualInformation(float("nan"), float("nan"), n, bins, float("nan"))
    a = _discretise(xa, bins)
    b = _discretise(ya, bins)
    observed = _mi_from_codes(a, b)
    bx, by = len(np.unique(a)), len(np.unique(b))
    corrected = max(observed - (bx - 1) * (by - 1) / (2 * n), 0.0)
    rng = np.random.default_rng(seed)
    hits = 0
    for _ in range(permutations):
        if _mi_from_codes(a, rng.permutation(b)) >= observed:
            hits += 1
    p = (hits + 1) / (permutations + 1)
    return MutualInformation(observed, corrected, n, bins, p)


@dataclass(frozen=True)
class OLSResult:
    coef: list[float]
    se_hac: list[float]
    p_hac: list[float]
    r2: float
    n: int
    hac_lags: int


def ols_hac(y: Array, X: Array, *, hac_lags: int = 5) -> OLSResult:
    """OLS with an intercept and Newey-West (HAC) standard errors."""
    yv = np.asarray(y, dtype=float)
    Xv = np.asarray(X, dtype=float).reshape(len(yv), -1)
    data = _joint(yv, *Xv.T)
    yv, cols = data[0], data[1:]
    n = len(yv)
    design = np.column_stack([np.ones(n), *cols])
    k = design.shape[1]
    beta, *_ = np.linalg.lstsq(design, yv, rcond=None)
    resid = yv - design @ beta
    xtx_inv = np.linalg.pinv(design.T @ design)
    meat = (design * resid[:, None]).T @ (design * resid[:, None])
    for lag in range(1, hac_lags + 1):
        w = 1 - lag / (hac_lags + 1)
        gamma = (design[lag:] * resid[lag:, None]).T @ (design[:-lag] * resid[:-lag, None])
        meat += w * (gamma + gamma.T)
    cov = xtx_inv @ meat @ xtx_inv
    se = np.sqrt(np.clip(np.diag(cov), 0, None))
    dof = max(n - k, 1)
    t = beta / np.where(se == 0, np.nan, se)
    p = 2 * sps.t.sf(np.abs(t), df=dof)
    ss_res = float(resid @ resid)
    ss_tot = float(((yv - yv.mean()) ** 2).sum())
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else float("nan")
    return OLSResult(
        coef=[float(v) for v in beta],
        se_hac=[float(v) for v in se],
        p_hac=[float(v) for v in p],
        r2=float(r2),
        n=n,
        hac_lags=hac_lags,
    )


def ljung_box(x: Array, lags: int = 10) -> tuple[float, float, int]:
    """Ljung-Box Q statistic, p-value and n for autocorrelation up to ``lags``."""
    (xa,) = _joint(x)
    n = len(xa)
    if n <= lags + 1:
        return float("nan"), float("nan"), n
    xc = xa - xa.mean()
    denom = float(xc @ xc)
    if denom == 0:
        return float("nan"), float("nan"), n
    q = 0.0
    for k in range(1, lags + 1):
        rho = float(xc[k:] @ xc[:-k]) / denom
        q += rho**2 / (n - k)
    q *= n * (n + 2)
    return float(q), float(sps.chi2.sf(q, df=lags)), n


def lead_lag(x: Array, y: Array, max_lag: int) -> list[dict[str, float]]:
    """Correlation of x(t) with y(t+k) for k in [-max_lag, max_lag].

    Positive k means x leads y. Inputs should be stationary (differenced) series; correlating
    levels of trending series produces spurious results. Each lag reports its own n and p.
    """
    xv = np.asarray(x, dtype=float)
    yv = np.asarray(y, dtype=float)
    out: list[dict[str, float]] = []
    for k in range(-max_lag, max_lag + 1):
        if k >= 0:
            a, b = xv[: len(xv) - k] if k else xv, yv[k:]
        else:
            a, b = xv[-k:], yv[: len(yv) + k]
        c = pearson(a, b)
        out.append({"lag": float(k), "r": c.r, "n": float(c.n), "p_value": c.p_value})
    return out


def conditional_correlation(
    x: Array, y: Array, condition: Array, *, quantiles: tuple[float, float] = (1 / 3, 2 / 3)
) -> dict[str, Correlation]:
    """Correlation of x and y within low / middle / high terciles of ``condition``."""
    xa, ya, ca = _joint(x, y, condition)
    lo, hi = np.quantile(ca, quantiles)
    groups = {
        "low": ca <= lo,
        "middle": (ca > lo) & (ca <= hi),
        "high": ca > hi,
    }
    return {name: pearson(xa[mask], ya[mask]) for name, mask in groups.items()}


def robust_zscores(x: Array) -> Array:
    """Median/MAD z-scores; robust to the outliers they are meant to find."""
    xa = np.asarray(x, dtype=float)
    med = np.nanmedian(xa)
    mad = np.nanmedian(np.abs(xa - med)) * 1.4826
    if mad == 0:
        return np.zeros_like(xa)
    return (xa - med) / mad


def binary_segmentation(
    x: Array, *, max_changes: int = 5, min_size: int = 20
) -> list[dict[str, float]]:
    """Mean-shift change points by binary segmentation with a BIC-style penalty.

    Returns indices (0-based, first index of the new segment) with the SSE reduction that
    justified each split. Deterministic and cheap; it is a screen, not a formal test.
    """
    (xa,) = _joint(np.asarray(x, dtype=float))
    n = len(xa)
    if n < 2 * min_size:
        return []
    sigma2 = float(np.var(np.diff(xa)) / 2) or 1e-12
    penalty = 2 * sigma2 * np.log(n)
    segments: list[tuple[int, int]] = [(0, n)]
    found: list[dict[str, float]] = []
    while segments and len(found) < max_changes:
        best: tuple[float, int, int, int] | None = None
        for idx, (lo, hi) in enumerate(segments):
            seg = xa[lo:hi]
            if len(seg) < 2 * min_size:
                continue
            total = float(((seg - seg.mean()) ** 2).sum())
            cs = np.cumsum(seg)
            cs2 = np.cumsum(seg**2)
            for t in range(min_size, len(seg) - min_size + 1):
                left_n, right_n = t, len(seg) - t
                left_sum, right_sum = cs[t - 1], cs[-1] - cs[t - 1]
                left_sse = cs2[t - 1] - left_sum**2 / left_n
                right_sse = (cs2[-1] - cs2[t - 1]) - right_sum**2 / right_n
                gain = total - (left_sse + right_sse)
                if best is None or gain > best[0]:
                    best = (gain, idx, lo + t, t)
        if best is None or best[0] <= penalty:
            break
        gain, idx, cut, _ = best
        lo, hi = segments.pop(idx)
        segments.extend([(lo, cut), (cut, hi)])
        found.append({"index": float(cut), "sse_reduction": float(gain), "penalty": float(penalty)})
    return sorted(found, key=lambda d: d["index"])


@dataclass(frozen=True)
class PCAResult:
    explained_variance_ratio: list[float]
    loadings: list[list[float]]
    scores: Array


def pca(X: Array, components: int = 2) -> PCAResult:
    """PCA on standardised columns. Rows with any NaN are dropped; the caller must check n."""
    Xv = np.asarray(X, dtype=float)
    keep = np.all(np.isfinite(Xv), axis=1)
    Z = Xv[keep]
    Z = (Z - Z.mean(axis=0)) / np.where(Z.std(axis=0) == 0, 1, Z.std(axis=0))
    _, s, vt = np.linalg.svd(Z, full_matrices=False)
    var = s**2 / max(len(Z) - 1, 1)
    ratio = var / var.sum()
    k = min(components, len(s))
    return PCAResult(
        explained_variance_ratio=[float(v) for v in ratio[:k]],
        loadings=[[float(v) for v in row] for row in vt[:k]],
        scores=Z @ vt[:k].T,
    )


def kmeans_labels(X: Array, k: int, seed: int = 0) -> NDArray[np.int64]:
    """Deterministic k-means on standardised data (k-means++ with a fixed seed)."""
    Xv = np.asarray(X, dtype=float)
    Z = (Xv - Xv.mean(axis=0)) / np.where(Xv.std(axis=0) == 0, 1, Xv.std(axis=0))
    rng = np.random.default_rng(seed)
    _, labels = kmeans2(Z, k, minit="++", seed=rng)
    return labels.astype(np.int64)
