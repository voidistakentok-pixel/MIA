from __future__ import annotations

import numpy as np
import pytest

from mia.strategy.backtest import MIN_BARS, InsufficientHistory, run_backtest
from mia.strategy.rules import RULES, donchian_breakout, rsi_reversion, sma_cross


def _dates(n: int) -> list[str]:
    return [f"2000-01-{i:02d}" if i < 32 else f"2000-02-{i - 31:02d}" for i in range(n)]


def _random_walk(n: int, seed: int = 1) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    open_ = np.concatenate([[close[0]], close[:-1]]) * np.exp(rng.normal(0, 0.002, n))
    return open_, close


def test_sma_cross_is_flat_until_slow_average_exists():
    close = np.linspace(1, 200, 300)
    exposure = sma_cross(close, 5, 20)
    assert exposure[:19].sum() == 0
    assert exposure[-1] == 1.0  # steadily rising: fast above slow


def test_sma_cross_rejects_bad_windows():
    with pytest.raises(ValueError):
        sma_cross(np.ones(50), 20, 10)


def test_donchian_enters_on_new_high_and_exits_on_low():
    up = np.arange(1.0, 31.0)
    down = np.arange(30.0, 0.0, -1.0)
    exposure = donchian_breakout(np.concatenate([up, down]), entry=10)
    assert exposure[:10].sum() == 0
    assert exposure[10] == 1.0
    assert exposure[-1] == 0.0


def test_rsi_reversion_buys_oversold_and_sells_overbought():
    falling = np.linspace(100, 50, 40)
    rising = np.linspace(50, 120, 60)
    exposure = rsi_reversion(np.concatenate([falling, rising]), 14, 30, 70)
    assert exposure[:14].sum() == 0
    assert exposure.max() == 1.0
    assert exposure[-1] == 0.0


def test_every_rule_has_a_grid_and_runs():
    open_, close = _random_walk(MIN_BARS + 50)
    for name, spec in RULES.items():
        assert spec.grid, name
        out = run_backtest(_dates(len(close)), open_, close, name)
        assert out["configs_tried"] == len(spec.grid)


def test_costs_reduce_returns_on_a_trending_rule():
    open_, close = _random_walk(MIN_BARS + 50, seed=3)
    dates = _dates(len(close))
    free = run_backtest(dates, open_, close, "sma_cross", cost_bps=0)
    costly = run_backtest(dates, open_, close, "sma_cross", cost_bps=50)
    # Costs only shrink each day's growth factor, so every setting's CAGR can only fall.
    for before, after in zip(free["sweep"], costly["sweep"], strict=True):
        assert after["in_sample_cagr"] <= before["in_sample_cagr"] + 1e-12


def test_holdout_is_reported_and_excluded_from_selection():
    open_, close = _random_walk(MIN_BARS + 50, seed=5)
    out = run_backtest(_dates(len(close)), open_, close, "donchian_breakout", oos_fraction=0.4)
    split = out["split_date"]
    assert out["out_of_sample"]["start"] == split
    assert out["in_sample"]["end"] < split
    best = max(
        (row for row in out["sweep"] if row["in_sample_sharpe"] is not None),
        key=lambda row: row["in_sample_sharpe"],
    )
    assert out["params"] == best["params"]


def test_buy_and_hold_benchmark_on_flat_prices_earns_nothing():
    n = MIN_BARS + 50
    flat = np.full(n, 100.0)
    out = run_backtest(_dates(n), flat, flat, "sma_cross", cost_bps=0)
    assert out["out_of_sample"]["benchmark"]["total_return"] == pytest.approx(0.0)


def test_too_little_history_is_refused():
    open_, close = _random_walk(MIN_BARS - 1)
    with pytest.raises(InsufficientHistory):
        run_backtest(_dates(len(close)), open_, close, "sma_cross")


def test_invalid_inputs_are_refused():
    open_, close = _random_walk(MIN_BARS + 5)
    dates = _dates(len(close))
    with pytest.raises(KeyError):
        run_backtest(dates, open_, close, "nope")
    with pytest.raises(ValueError):
        run_backtest(dates, open_, close, "sma_cross", oos_fraction=0.9)
    with pytest.raises(ValueError):
        run_backtest(dates, open_, close, "sma_cross", cost_bps=500)
