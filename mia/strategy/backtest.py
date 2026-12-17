"""Daily backtest of long-only rules, with next-open execution, costs and a holdout.

Timing: a rule decides exposure at the close of day t and the position changes at the open of
day t+1. Day j earns the overnight move from the close of j-1 to the open of j at the position
held overnight, then the move from the open to the close of j at the position taken at the open.
Costs are charged on the fraction of equity traded at each open.

The first `1 - oos_fraction` of days is the in-sample period, used to pick the setting with the
best in-sample Sharpe. The last `oos_fraction` is the holdout: it is reported, never used for
selection. Adjusted prices are expected, so splits and dividends do not appear as returns.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from mia.market.indicators import TRADING_DAYS
from mia.research.validation import deflated_sharpe, downside_ratios
from mia.strategy.rules import RULES

MIN_BARS = 400
OOS_DEFAULT = 0.4
OOS_BOUNDS = (0.2, 0.5)
COST_BPS_MAX = 100.0

CAVEATS = (
    "Daily bars only. Fills assume the next open, with no market impact and no gap limits.",
    "Costs are a flat cost in basis points per unit of equity traded, not a spread model.",
    "Results are hypothetical. They do not predict live performance.",
    "The setting is chosen in-sample from a small grid. Only the holdout result is out of "
    "sample, and it is one holdout: a good result there still needs confirming on new data.",
)


class InsufficientHistory(ValueError):
    """Raised when there are too few bars for an in-sample and holdout split."""


def _returns(
    open_: np.ndarray, close: np.ndarray, exposure: np.ndarray, cost_rate: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Daily strategy returns, the position held each day and the fraction traded at its open."""
    n = len(close)
    held = np.zeros(n)
    held[1:] = exposure[:-1]
    prev = np.concatenate([[0.0], held[:-1]])
    gap = np.zeros(n)
    intraday = np.zeros(n)
    gap[1:] = open_[1:] / close[:-1] - 1.0
    intraday[1:] = close[1:] / open_[1:] - 1.0
    traded = np.abs(held - prev)
    factor = (1.0 + prev * gap) * (1.0 - traded * cost_rate) * (1.0 + held * intraday)
    return factor - 1.0, held, traded


def _stats(r: np.ndarray, held: np.ndarray, traded: np.ndarray) -> dict[str, Any]:
    """Summary of one window of daily returns. `r` is the window's returns, starting flat."""
    n = len(r)
    if n < 2:
        raise InsufficientHistory("a period needs at least two days")
    eq = np.cumprod(1.0 + r)
    years = n / TRADING_DAYS
    total = float(eq[-1] - 1.0)
    cagr = float(eq[-1] ** (1.0 / years) - 1.0) if eq[-1] > 0 else -1.0
    sd = float(r.std(ddof=1))
    mean = float(r.mean())
    sharpe = mean / sd * math.sqrt(TRADING_DAYS) if sd > 0 else None
    t_stat = mean / (sd / math.sqrt(n)) if sd > 0 else None
    p_value = math.erfc(abs(t_stat) / math.sqrt(2)) if t_stat is not None else None
    curve = np.concatenate([[1.0], eq])
    drawdown = float((curve / np.maximum.accumulate(curve) - 1.0).min())
    exposed = held > 0
    return {
        "days": n,
        "total_return": total,
        "cagr": cagr,
        "volatility": sd * math.sqrt(TRADING_DAYS),
        "sharpe": sharpe,
        "max_drawdown": drawdown,
        "exposure": float(held.mean()),
        "entries": int(np.sum((traded > 0) & exposed)),
        "turnover_per_year": float(traded.sum() / years),
        "hit_rate": float((r[exposed] > 0).mean()) if exposed.any() else None,
        "mean_return_p_value": p_value,
        **downside_ratios(r, TRADING_DAYS),
    }


def _window(r: np.ndarray, held: np.ndarray, traded: np.ndarray, lo: int, hi: int):
    return _stats(r[lo:hi], held[lo:hi], traded[lo:hi])


def run_backtest(
    dates: list[str],
    open_: np.ndarray,
    close: np.ndarray,
    rule: str,
    cost_bps: float = 5.0,
    oos_fraction: float = OOS_DEFAULT,
) -> dict[str, Any]:
    """Sweep one rule's settings on the in-sample period, then report the holdout."""
    if rule not in RULES:
        raise KeyError(rule)
    if not OOS_BOUNDS[0] <= oos_fraction <= OOS_BOUNDS[1]:
        raise ValueError(f"oos_fraction must be between {OOS_BOUNDS[0]} and {OOS_BOUNDS[1]}")
    if not 0.0 <= cost_bps <= COST_BPS_MAX:
        raise ValueError(f"cost_bps must be between 0 and {COST_BPS_MAX:g}")
    n = len(close)
    if not (len(dates) == len(open_) == n):
        raise ValueError("dates, open and close must have the same length")
    if n < MIN_BARS:
        raise InsufficientHistory(f"need at least {MIN_BARS} daily bars; {n} stored")

    spec = RULES[rule]
    cost_rate = cost_bps / 10_000.0
    split = int(round(n * (1.0 - oos_fraction)))
    # Day 0 has no prior close, so both periods start at day 1 and the split sits on a day.
    periods = {"in_sample": (1, split), "out_of_sample": (split, n)}

    sweep = []
    best: tuple[float, int] | None = None
    for index, params in enumerate(spec.grid):
        exposure = spec.fn(close, **params)
        r, held, traded = _returns(open_, close, exposure, cost_rate)
        is_stats = _window(r, held, traded, *periods["in_sample"])
        oos_stats = _window(r, held, traded, *periods["out_of_sample"])
        sweep.append(
            {
                "params": params,
                "in_sample": is_stats,
                "out_of_sample": oos_stats,
            }
        )
        score = is_stats["sharpe"]
        if score is not None and (best is None or score > best[0]):
            best = (score, index)
    if best is None:
        # Every setting was flat or constant in-sample. Report the first, with no Sharpe.
        best = (float("-inf"), 0)

    chosen = sweep[best[1]]
    # Per-period Sharpe of every setting tried: the chosen one is judged against the whole search.
    trial_sharpes = [
        row["in_sample"]["sharpe"] / math.sqrt(TRADING_DAYS)
        for row in sweep
        if row["in_sample"]["sharpe"] is not None
    ]
    exposure = spec.fn(close, **spec.grid[best[1]])
    r, held, traded = _returns(open_, close, exposure, cost_rate)
    bench_exposure = np.ones(n)
    br, bheld, btraded = _returns(open_, close, bench_exposure, cost_rate)

    result: dict[str, Any] = {
        "rule": rule,
        "label": spec.label,
        "params": spec.grid[best[1]],
        "cost_bps": cost_bps,
        "oos_fraction": oos_fraction,
        "bars": n,
        "configs_tried": len(spec.grid),
        "split_date": dates[split],
        "start": dates[0],
        "end": dates[-1],
        "in_sample": {
            "start": dates[periods["in_sample"][0]],
            "end": dates[split - 1],
            "strategy": chosen["in_sample"],
            "benchmark": _window(br, bheld, btraded, *periods["in_sample"]),
        },
        "out_of_sample": {
            "start": dates[split],
            "end": dates[-1],
            "strategy": chosen["out_of_sample"],
            "benchmark": _window(br, bheld, btraded, *periods["out_of_sample"]),
        },
        "equity": {
            "dates": dates,
            "strategy": np.round(np.cumprod(1.0 + r), 6).tolist(),
            "benchmark": np.round(np.cumprod(1.0 + br), 6).tolist(),
        },
        "sweep": [
            {
                "params": row["params"],
                "in_sample_sharpe": row["in_sample"]["sharpe"],
                "in_sample_cagr": row["in_sample"]["cagr"],
                "out_of_sample_sharpe": row["out_of_sample"]["sharpe"],
                "out_of_sample_cagr": row["out_of_sample"]["cagr"],
            }
            for row in sweep
        ],
        "caveats": list(CAVEATS),
    }
    oos_s = result["out_of_sample"]["strategy"]["cagr"]
    oos_b = result["out_of_sample"]["benchmark"]["cagr"]
    result["out_of_sample"]["excess_cagr"] = oos_s - oos_b
    result["selection"] = _selection_check(r, split, trial_sharpes)
    return result


def _selection_check(r: np.ndarray, split: int, trial_sharpes: list[float]) -> dict[str, Any]:
    """Probability the chosen in-sample Sharpe survives the search over every tried setting.

    Uses in-sample days only. `probability` near 1 means the pick is unlikely to be luck from
    searching `n_trials` settings. Returns `None` when there is too little history or no Sharpe.
    """
    if not trial_sharpes or split - 1 < 4:
        return {"probability": None, "n_trials": len(trial_sharpes)}
    try:
        out = deflated_sharpe(r[1:split], trial_sharpes)
    except ValueError:
        return {"probability": None, "n_trials": len(trial_sharpes)}
    if not math.isfinite(out["probability"]):
        return {"probability": None, "n_trials": out["n_trials"]}
    return {
        "probability": out["probability"],
        "benchmark_sharpe_annual": out["benchmark_sharpe"] * math.sqrt(TRADING_DAYS),
        "n_trials": out["n_trials"],
    }
