"""Long-only entry and exit rules for the strategy lab.

Each rule maps a close series to a 0/1 exposure decided at that close. The backtest executes the
decision at the next open, so no rule can trade on a bar it has not yet seen. Every rule uses a
small fixed grid of settings; the backtest reports how many settings were tried.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from mia.market.indicators import rsi, sma


def sma_cross(close: np.ndarray, fast: int, slow: int) -> np.ndarray:
    """Hold while the fast average is above the slow average."""
    if not 1 <= fast < slow:
        raise ValueError("need 1 <= fast < slow")
    f = sma(close, fast)
    s = sma(close, slow)
    return np.where(np.isnan(s), 0.0, (f > s).astype(float))


def rsi_reversion(close: np.ndarray, period: int, low: float, high: float) -> np.ndarray:
    """Buy when RSI falls below `low`; sell when it rises above `high`."""
    if not 0 < low < high < 100:
        raise ValueError("need 0 < low < high < 100")
    r = rsi(close, period)
    out = np.zeros(len(close))
    held = 0.0
    for i, value in enumerate(r):
        if np.isnan(value):
            continue
        if held == 0.0 and value < low:
            held = 1.0
        elif held == 1.0 and value > high:
            held = 0.0
        out[i] = held
    return out


def donchian_breakout(close: np.ndarray, entry: int) -> np.ndarray:
    """Buy on a close above the prior `entry`-bar high; sell on a close below the prior
    `entry // 2`-bar low."""
    if entry < 2:
        raise ValueError("entry window must be at least 2")
    exit_window = max(entry // 2, 1)
    out = np.zeros(len(close))
    held = 0.0
    for i in range(len(close)):
        if held == 1.0:
            if i >= exit_window and close[i] < close[i - exit_window : i].min():
                held = 0.0
        elif i >= entry and close[i] > close[i - entry : i].max():
            held = 1.0
        out[i] = held
    return out


@dataclass(frozen=True)
class RuleSpec:
    name: str
    label: str
    description: str
    grid: tuple[dict[str, Any], ...]
    fn: Callable[..., np.ndarray]


RULES: dict[str, RuleSpec] = {
    "sma_cross": RuleSpec(
        name="sma_cross",
        label="Moving-average crossover",
        description="Long while the fast simple average is above the slow one.",
        grid=tuple({"fast": f, "slow": s} for f in (10, 20, 50) for s in (50, 100, 200) if f < s),
        fn=sma_cross,
    ),
    "rsi_reversion": RuleSpec(
        name="rsi_reversion",
        label="RSI mean reversion",
        description="Buy oversold readings of Wilder's RSI; exit when overbought.",
        grid=tuple(
            {"period": p, "low": lo, "high": hi}
            for p in (7, 14)
            for lo in (20, 30)
            for hi in (60, 70)
        ),
        fn=rsi_reversion,
    ),
    "donchian_breakout": RuleSpec(
        name="donchian_breakout",
        label="Donchian channel breakout",
        description="Buy new highs over the look-back; exit on a shorter-look-back low.",
        grid=tuple({"entry": n} for n in (20, 55, 100)),
        fn=donchian_breakout,
    ),
}
