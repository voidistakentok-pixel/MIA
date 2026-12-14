"""Out-of-sample scoring: benchmark skill, HLN Diebold-Mariano tests, coverage and VIX regimes.

Loss is squared error for every target (for direction this is the Brier score). Skill is
``1 - MSE(model) / MSE(benchmark)``; positive means the model beats the benchmark. The
Diebold-Mariano differential is ``e_benchmark^2 - e_model^2``, so a positive statistic favours
the model. The HLN small-sample correction with a Bartlett kernel of lag ``h - 1`` is applied.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import stats

from mia.forecasting.features import DIRECTION_CUTOFF, Dataset

VIX_REGIME_THRESHOLD = 20.0
SPLITS = ("development", "holdout", "full")


@dataclass(frozen=True)
class Score:
    n: int
    mse: float
    mae: float
    benchmark_mse: float
    skill: float
    dm_stat: float
    dm_p: float
    hit_rate: float | None
    coverage: float | None
    interval_width: float | None

    def as_dict(self) -> dict[str, float | int | None]:
        return {
            "n": self.n,
            "mse": _f(self.mse),
            "mae": _f(self.mae),
            "benchmark_mse": _f(self.benchmark_mse),
            "skill": _f(self.skill),
            "dm_stat": _f(self.dm_stat),
            "dm_p": _f(self.dm_p),
            "hit_rate": _f(self.hit_rate),
            "coverage": _f(self.coverage),
            "interval_width": _f(self.interval_width),
        }


_EMPTY = Score(0, np.nan, np.nan, np.nan, np.nan, np.nan, np.nan, None, None, None)


def _f(x: float | None) -> float | None:
    if x is None or not np.isfinite(x):
        return None
    return float(x)


def hln_dm(d: np.ndarray, horizon: int) -> tuple[float, float]:
    """Harvey-Leybourne-Newbold corrected Diebold-Mariano test on a loss differential ``d``."""
    n = d.size
    if n < 10:
        return float("nan"), float("nan")
    dbar = float(d.mean())
    centred = d - dbar
    lag = max(horizon - 1, 0)
    lrv = float(centred @ centred) / n
    for k in range(1, min(lag, n - 1) + 1):
        gamma = float(centred[k:] @ centred[:-k]) / n
        lrv += 2.0 * (1.0 - k / (lag + 1)) * gamma
    if lrv <= 0:
        return float("nan"), float("nan")
    dm = dbar / np.sqrt(lrv / n)
    h = horizon
    correction = np.sqrt((n + 1 - 2 * h + h * (h - 1) / n) / n)
    stat = float(dm * correction)
    p = float(2.0 * stats.t.sf(abs(stat), df=n - 1))
    return stat, p


def score(
    ds: Dataset,
    pred: np.ndarray,
    bench: np.ndarray,
    mask: np.ndarray,
    lower: np.ndarray | None = None,
    upper: np.ndarray | None = None,
) -> Score:
    """Score predictions on the rows selected by ``mask`` (already restricted to finite values)."""
    idx = np.flatnonzero(mask)
    if idx.size == 0:
        return _EMPTY
    y = ds.y[idx]
    p = pred[idx]
    b = bench[idx]
    e_m = y - p
    e_b = y - b
    mse_m = float(np.mean(e_m**2))
    mse_b = float(np.mean(e_b**2))
    skill = 1.0 - mse_m / mse_b if mse_b > 0 else float("nan")
    dm_stat, dm_p = hln_dm(e_b**2 - e_m**2, ds.spec.horizon)
    hit = None
    if ds.spec.kind == "direction":
        hit = float(np.mean((p >= 0.5) == (y >= 0.5)))
    coverage = width = None
    if lower is not None and upper is not None:
        lo = lower[idx]
        hi = upper[idx]
        covered = np.isfinite(lo) & np.isfinite(hi)
        if covered.any():
            coverage = float(np.mean((y[covered] >= lo[covered]) & (y[covered] <= hi[covered])))
            width = float(np.mean(hi[covered] - lo[covered]))
    return Score(
        n=int(idx.size),
        mse=mse_m,
        mae=float(np.mean(np.abs(e_m))),
        benchmark_mse=mse_b,
        skill=skill,
        dm_stat=dm_stat,
        dm_p=dm_p,
        hit_rate=hit,
        coverage=coverage,
        interval_width=width,
    )


def evaluate(
    ds: Dataset,
    pred: np.ndarray,
    bench: np.ndarray,
    lower: np.ndarray | None = None,
    upper: np.ndarray | None = None,
) -> dict[str, object]:
    """Scores for the development, holdout and full splits, plus VIX regime breakdowns."""
    base = np.isfinite(pred) & np.isfinite(bench) & ds.eligible
    origins = np.array([d.toordinal() for d in ds.origins])
    cut = DIRECTION_CUTOFF.toordinal()
    dev = base & (origins < cut)
    hold = base & (origins >= cut)
    out: dict[str, object] = {
        "development": score(ds, pred, bench, dev, lower, upper).as_dict(),
        "holdout": score(ds, pred, bench, hold, lower, upper).as_dict(),
        "full": score(ds, pred, bench, base, lower, upper).as_dict(),
    }
    regimes: dict[str, object] = {}
    vix_col = _vix_column(ds)
    if vix_col is not None:
        vix = ds.X[:, vix_col]
        high = vix > VIX_REGIME_THRESHOLD
        regimes = {
            "vix_above_20": score(ds, pred, bench, base & high, lower, upper).as_dict(),
            "vix_at_or_below_20": score(ds, pred, bench, base & ~high, lower, upper).as_dict(),
        }
    out["regimes"] = regimes
    return out


def _vix_column(ds: Dataset) -> int | None:
    name = "FRED.VIXCLS:lvl"
    return ds.names.index(name) if name in ds.names else None
