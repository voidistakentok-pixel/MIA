"""Versioned, reproducible price features computed from adjusted bars.

A feature's code and version identify its formula. Changing a formula means a new version, never
an edit: old values stay reproducible. Features use trailing windows only, so a value on date D
never depends on a bar after D. Inputs are the adjusted series from ``mia.market.adjust``.

Windows count bars, not calendar days. A gap in the stored bars therefore widens a window in
calendar time. The registry records each formula so that the meaning is visible to the caller.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import polars as pl

TRADING_DAYS = 252


@dataclass(frozen=True)
class FeatureSpec:
    code: str
    version: int
    family: str
    description: str
    expr: Callable[[], pl.Expr]
    parameters: dict[str, int | float | str]

    @property
    def key(self) -> str:
        return f"{self.code}@v{self.version}"


def _ret(n: int) -> Callable[[], pl.Expr]:
    return lambda: pl.col("adj_close").pct_change(n)


def _sma(n: int) -> Callable[[], pl.Expr]:
    return lambda: pl.col("adj_close").rolling_mean(window_size=n)


def _vol(n: int) -> Callable[[], pl.Expr]:
    def expr() -> pl.Expr:
        log_ret = (pl.col("adj_close") / pl.col("adj_close").shift(1)).log()
        return log_ret.rolling_std(window_size=n) * math.sqrt(TRADING_DAYS)

    return expr


def _drawdown() -> pl.Expr:
    return pl.col("adj_close") / pl.col("adj_close").cum_max() - 1.0


def _dollar_volume(n: int) -> Callable[[], pl.Expr]:
    return lambda: (pl.col("adj_close") * pl.col("adj_volume")).rolling_mean(window_size=n)


def _spec(
    code: str, family: str, description: str, expr: Callable[[], pl.Expr], **params
) -> FeatureSpec:
    return FeatureSpec(code, 1, family, description, expr, params)


REGISTRY: dict[str, FeatureSpec] = {
    spec.code: spec
    for spec in (
        _spec("ret_1d", "momentum", "Simple return over 1 bar", _ret(1), bars=1),
        _spec("ret_5d", "momentum", "Simple return over 5 bars", _ret(5), bars=5),
        _spec("ret_21d", "momentum", "Simple return over 21 bars", _ret(21), bars=21),
        _spec("ret_63d", "momentum", "Simple return over 63 bars", _ret(63), bars=63),
        *(
            _spec(
                f"sma_{n}",
                "trend",
                f"{n}-bar simple moving average of adjusted close",
                _sma(n),
                bars=n,
            )
            for n in (20, 50, 200)
        ),
        _spec(
            "vol_21d",
            "volatility",
            "21-bar sample standard deviation of log returns, annualised by 252",
            _vol(21),
            bars=21,
            annualisation=TRADING_DAYS,
        ),
        _spec(
            "drawdown",
            "risk",
            "Adjusted close relative to its running maximum since the first stored bar",
            _drawdown,
        ),
        _spec(
            "dollar_volume_21d",
            "liquidity",
            "21-bar mean of adjusted close times adjusted volume",
            _dollar_volume(21),
            bars=21,
        ),
    )
}


class FeatureError(ValueError):
    """Raised for an unknown feature code."""


def compute_features(adjusted: pl.DataFrame, codes: Sequence[str] | None = None) -> pl.DataFrame:
    """Return ``price_date`` plus one column per requested feature code.

    ``adjusted`` must hold ``price_date``, ``adj_close`` and ``adj_volume``, sorted by date, for
    a single listing covering the full history that the caller wants features for.
    """
    selected = list(codes) if codes else list(REGISTRY)
    unknown = [c for c in selected if c not in REGISTRY]
    if unknown:
        raise FeatureError(f"unknown feature code(s): {', '.join(unknown)}")
    frame = adjusted.sort("price_date")
    return frame.select(
        "price_date",
        *[REGISTRY[c].expr().alias(c) for c in selected],
    )
