"""Walk-forward price forecast for one stock.

The benchmark is a zero-drift random walk with EWMA volatility (RiskMetrics,
lambda 0.94). A trailing-drift candidate (half the 126-day mean daily log return)
is adopted only if it cuts the training error by more than 1% and does not lose on the
holdout. The holdout is therefore used as a gate as well as for reporting, so the
holdout skill shown is slightly optimistic. On simulated random walks this gate
adopts trailing drift about 2.5% of the time; on a simulated trend it always does.
Bands are empirical quantiles of standardised outcomes, so they are calibrated to
the stock's own past. A directional call is made only if the trailing drift also
beats chance on non-overlapping holdout forecasts (one-sided binomial p < 0.05,
at least 30 forecasts). Otherwise the forecast says it makes no direction call.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from typing import Any

import numpy as np
from scipy.stats import binomtest, norm

LAMBDA = 0.94
HORIZON_MAX = 21
MIN_HISTORY = 120
MOMENTUM_WINDOW = 126
SHRINK = 0.5
VOL_SEED_BARS = 20
MIN_EVIDENCE_ORIGINS = 60
MIN_CALIBRATION_POINTS = 50
MIN_DIRECTION_N = 30
DIRECTION_ALPHA = 0.05
DRIFT_MARGIN = 0.01
BANDS = (50, 80, 95)
MIN_BARS = MIN_HISTORY + MIN_EVIDENCE_ORIGINS


def _ewma_variance_states(r: np.ndarray) -> np.ndarray:
    """State[t] is the variance forecast for the return after close t, using only r[:t]."""
    state = np.empty(len(r) + 1)
    state[0] = float(np.var(r[:VOL_SEED_BARS]))
    for k in range(len(r)):
        state[k + 1] = LAMBDA * state[k] + (1 - LAMBDA) * r[k] ** 2
    return state


def _trailing_drift(r: np.ndarray, t: int) -> float:
    """Daily drift from the 126 returns up to close t, shrunk toward zero."""
    window = r[max(0, t - MOMENTUM_WINDOW) : t]
    return SHRINK * float(window.mean())


def _origin_table(lc: np.ndarray, r: np.ndarray, var: np.ndarray, horizon: int):
    origins = np.arange(MIN_HISTORY, len(lc) - 1)
    n = len(lc)
    sigma = np.empty(len(origins))
    drift = np.empty(len(origins))
    outcome = np.full((len(origins), horizon), np.nan)
    for row, t in enumerate(origins):
        sigma[row] = math.sqrt(var[t])
        drift[row] = _trailing_drift(r, int(t))
        for h in range(1, min(horizon, n - 1 - int(t)) + 1):
            outcome[row, h - 1] = lc[t + h] - lc[t]
    return origins, sigma, drift, outcome


def _quantile_multipliers(z: np.ndarray) -> dict[int, tuple[float, float]]:
    """Central-band multipliers for each level. Falls back to normal quantiles if too few points."""
    z = z[np.isfinite(z)]
    multipliers: dict[int, tuple[float, float]] = {}
    for level in BANDS:
        tail = (1 - level / 100) / 2
        if len(z) < MIN_CALIBRATION_POINTS:
            multipliers[level] = (float(norm.ppf(tail)), float(norm.ppf(1 - tail)))
        else:
            multipliers[level] = (float(np.quantile(z, tail)), float(np.quantile(z, 1 - tail)))
    return multipliers


def _coverage(
    outcome: np.ndarray,
    mean: np.ndarray,
    scale: np.ndarray,
    multipliers: dict[int, tuple[float, float]],
) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    valid = np.isfinite(outcome)
    for level, (lo, hi) in multipliers.items():
        inside = (outcome >= mean + lo * scale) & (outcome <= mean + hi * scale)
        out[str(level)] = float(inside[valid].mean()) if valid.any() else None
    return out


def _direction_test(outcome: np.ndarray, drift_h: np.ndarray, horizon: int) -> dict[str, Any]:
    """Non-overlapping holdout forecasts at the full horizon: did the drift sign match?"""
    hits = 0
    n = 0
    for row in range(0, outcome.shape[0], horizon):
        y = outcome[row, horizon - 1]
        mu = drift_h[row, horizon - 1]
        if not np.isfinite(y) or y == 0 or mu == 0:
            continue
        n += 1
        hits += int((y > 0) == (mu > 0))
    p_value = float(binomtest(hits, n, 0.5, alternative="greater").pvalue) if n else None
    return {"n": n, "hits": hits, "hit_rate": hits / n if n else None, "p_value": p_value}


def fit_walk(c: np.ndarray, horizon: int, unit: str = "day") -> dict[str, Any]:
    """Band forecast for a positive series sampled at a fixed interval.

    The caller checks that there are at least MIN_BARS values and that `horizon` is in
    range. Paths are in the series' own units, one value per step, with no date labels.
    """
    lc = np.log(c)
    r = np.diff(lc)
    var = _ewma_variance_states(r)
    origins, sigma, drift, outcome = _origin_table(lc, r, var, horizon)
    hs = np.arange(1, horizon + 1, dtype=float)
    drift_h = drift[:, None] * hs[None, :]
    scale = sigma[:, None] * np.sqrt(hs)[None, :]
    zero_h = np.zeros_like(drift_h)

    n_origins = len(origins)
    split = int(n_origins * 2 / 3)
    train = slice(0, split)
    test = slice(split, n_origins)

    def pooled_mae(rows: slice, mean: np.ndarray) -> float:
        y = outcome[rows]
        m = mean[rows]
        valid = np.isfinite(y)
        return float(np.mean(np.abs(y[valid] - m[valid])))

    def gain_over_walk(rows: slice) -> float:
        # A flat stretch has zero random-walk error; the drift cannot improve on it.
        walk_mae = pooled_mae(rows, zero_h)
        if walk_mae == 0:
            return 0.0
        return 1 - pooled_mae(rows, drift_h) / walk_mae

    train_gain = gain_over_walk(train)
    test_gain = gain_over_walk(test)
    test_mae_rw = pooled_mae(test, zero_h)
    drift_name = "trailing" if train_gain > DRIFT_MARGIN and test_gain > 0 else "zero"
    mean_h = drift_h if drift_name == "trailing" else zero_h

    train_z = ((outcome - mean_h) / scale)[train]
    multipliers = _quantile_multipliers(train_z[np.isfinite(train_z)])

    test_mae_model = pooled_mae(test, mean_h)
    test_hits = _direction_test(outcome[test], drift_h[test], horizon)

    # Live forecast from the last value.
    t_now = len(c) - 1
    sigma_now = math.sqrt(var[t_now])
    drift_now = _trailing_drift(r, t_now) if drift_name == "trailing" else 0.0
    mu_path = drift_now * hs
    sd_path = sigma_now * np.sqrt(hs)
    last_close = float(c[-1])
    bands = {
        str(level): {
            "low": (last_close * np.exp(mu_path + lo * sd_path)).tolist(),
            "high": (last_close * np.exp(mu_path + hi * sd_path)).tolist(),
        }
        for level, (lo, hi) in multipliers.items()
    }

    evidence_ok = (
        drift_name == "trailing"
        and test_hits["n"] >= MIN_DIRECTION_N
        and test_hits["p_value"] is not None
        and test_hits["p_value"] < DIRECTION_ALPHA
    )
    end_mu = float(mu_path[-1])
    if evidence_ok:
        direction_call = {
            "status": "call",
            "direction": "up" if end_mu > 0 else "down",
            "reason": (
                f"Holdout hit rate {test_hits['hit_rate']:.0%} over {test_hits['n']} "
                f"non-overlapping {horizon}-{unit} forecasts "
                f"(one-sided p={test_hits['p_value']:.3f})."
            ),
        }
    else:
        if drift_name == "zero":
            reason = (
                "Trailing drift did not beat a zero-drift random walk by enough on both halves "
                "of the history, so there is no price direction call."
            )
        elif test_hits["n"] < MIN_DIRECTION_N:
            reason = (
                f"Only {test_hits['n']} non-overlapping holdout forecasts; at least "
                f"{MIN_DIRECTION_N} are needed before a direction can be claimed."
            )
        else:
            reason = (
                f"Holdout hit rate {test_hits['hit_rate']:.0%} over {test_hits['n']} forecasts "
                f"(p={test_hits['p_value']:.3f}) is not distinguishable from a coin toss."
            )
        direction_call = {"status": "none", "direction": None, "reason": reason}

    return {
        "drift_model": drift_name,
        "last_close": last_close,
        "horizon": horizon,
        "median": (last_close * np.exp(mu_path)).tolist(),
        "bands": bands,
        "sigma": sigma_now,
        "direction": direction_call,
        "evidence": {
            "origins_total": int(n_origins),
            "train_origins": int(split),
            "holdout_origins": int(n_origins - split),
            "holdout_mae_random_walk": test_mae_rw,
            "holdout_mae_model": test_mae_model,
            "skill_vs_random_walk": (1 - test_mae_model / test_mae_rw) if test_mae_rw else None,
            "holdout_coverage": _coverage(outcome[test], mean_h[test], scale[test], multipliers),
            "nominal_coverage": {str(level): level / 100 for level in BANDS},
            "directional_test": test_hits,
        },
    }


def forecast(
    dates: Sequence[date], closes: Sequence[float], horizon: int = HORIZON_MAX
) -> dict[str, Any]:
    """Forecast closes for the next `horizon` trading days. Dates must be ascending."""
    if not 1 <= horizon <= HORIZON_MAX:
        raise ValueError(f"horizon must be between 1 and {HORIZON_MAX}")
    if len(dates) != len(closes):
        raise ValueError("dates and closes differ in length")
    c = np.asarray(closes, dtype=float)
    if not np.all(np.isfinite(c)) or np.any(c <= 0):
        raise ValueError("closes must be finite and positive")
    if len(c) < MIN_BARS:
        return {
            "status": "insufficient_history",
            "bars": int(len(c)),
            "bars_needed": MIN_BARS,
            "message": f"Needs at least {MIN_BARS} daily bars; {len(c)} stored.",
        }
    fit = fit_walk(c, horizon, unit="day")
    future_dates = [
        str(d)
        for d in np.busday_offset(
            np.datetime64(dates[-1]), np.arange(1, horizon + 1), roll="forward"
        )
    ]
    sigma_now = fit.pop("sigma")
    return {
        "status": "ok",
        "method": "EWMA-volatility random walk; drift chosen by walk-forward test",
        "last_date": dates[-1].isoformat(),
        "dates": future_dates,
        "daily_volatility": sigma_now,
        "annualised_volatility": sigma_now * math.sqrt(252),
        **fit,
    }
