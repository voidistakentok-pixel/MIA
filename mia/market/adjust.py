"""Point-in-time backward adjustment of daily bars. Computed on read; never stored.

For one listing with raw bars and corporate actions:

* A split with ratio ``r`` effective on ex-date ``E`` multiplies every raw price on a date before
  ``E`` by ``1/r`` and every raw volume by ``r``.
* A cash dividend ``D`` with ex-date ``E`` multiplies every raw price before ``E`` by
  ``1 - D / P``, where ``P`` is the last raw close before ``E``. Volume is unchanged.
* Symbol changes, mergers and delistings do not change prices.

Each bar's factor is the product of the factors of every action whose ex-date is after the bar,
so adjusted prices are continuous across events and the latest close equals the raw close.

Point in time: ``as_of`` keeps only bars and actions whose ``first_available`` is at or before
``as_of``, and for each business key only its newest version known by then. An action learned
after ``as_of`` is not applied, so a backtest run at ``as_of`` never uses later knowledge.

Arithmetic uses Float64 for speed. Stored values remain exact Decimals in PostgreSQL.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import polars as pl

PRICE_COLUMNS = ("open", "high", "low", "close")
BAR_COLUMNS = ("price_date", "source_code", "first_available", *PRICE_COLUMNS, "volume")
ACTION_COLUMNS = (
    "action_type",
    "ex_date",
    "ratio",
    "cash_amount",
    "source_code",
    "first_available",
)


class AdjustmentError(ValueError):
    """Raised when actions cannot be applied to the bars (e.g. a dividend above the prior close)."""


def newest_known(
    frame: pl.DataFrame, key: Sequence[str], as_of: datetime | None = None
) -> pl.DataFrame:
    """Keep, for each business key, the newest version known at ``as_of`` (all versions if None).

    Ties on ``first_available`` break on ``source_code`` so the result is deterministic.
    """
    if as_of is not None:
        frame = frame.filter(pl.col("first_available") <= as_of)
    return (
        frame.sort(["first_available", "source_code"])
        .unique(subset=list(key), keep="last", maintain_order=True)
        .sort(list(key))
    )


def _factor_terms(bars: pl.DataFrame, actions: pl.DataFrame) -> tuple[pl.Expr, pl.Expr]:
    """Build the cumulative price and volume factor expressions over ``bars``."""
    price_factor = pl.lit(1.0)
    volume_factor = pl.lit(1.0)
    closes = bars.sort("price_date")
    for act in actions.sort("ex_date").iter_rows(named=True):
        ex = act["ex_date"]
        if act["action_type"] == "split":
            ratio = float(act["ratio"])
            if ratio <= 0:
                raise AdjustmentError(f"split on {ex} has non-positive ratio {ratio}")
            pf, vf = 1.0 / ratio, ratio
        elif act["action_type"] == "cash_dividend":
            prior = closes.filter(pl.col("price_date") < ex)
            if prior.is_empty():
                continue  # the series starts after this ex-date, so no bar is affected
            prev_close = float(prior["close"][-1])
            cash = float(act["cash_amount"])
            pf = 1.0 - cash / prev_close
            if pf <= 0:
                raise AdjustmentError(
                    f"dividend {cash} on {ex} is not below the prior close {prev_close}"
                )
            vf = 1.0
        else:
            continue
        before_ex = pl.col("price_date") < ex
        price_factor = price_factor * pl.when(before_ex).then(pf).otherwise(1.0)
        volume_factor = volume_factor * pl.when(before_ex).then(vf).otherwise(1.0)
    return price_factor, volume_factor


def adjust_bars(
    bars: pl.DataFrame,
    actions: pl.DataFrame,
    as_of: datetime | None = None,
) -> pl.DataFrame:
    """Return ``bars`` (one listing, one source) with adjusted columns added.

    ``bars`` needs ``BAR_COLUMNS``; ``actions`` needs ``ACTION_COLUMNS`` and may hold several
    versions. The result keeps the raw columns and adds ``price_factor``, ``volume_factor``,
    ``adj_open``, ``adj_high``, ``adj_low``, ``adj_close`` and ``adj_volume``.
    """
    missing = [c for c in BAR_COLUMNS if c not in bars.columns]
    if missing:
        raise AdjustmentError(f"bars are missing columns: {missing}")
    bars = newest_known(bars, ["price_date"], as_of).sort("price_date")
    if as_of is not None:
        actions = actions.filter(pl.col("first_available") <= as_of)
    actions = newest_known(actions.select(list(ACTION_COLUMNS)), ["action_type", "ex_date"])
    price_factor, volume_factor = _factor_terms(bars, actions)
    return bars.with_columns(
        price_factor.alias("price_factor"),
        volume_factor.alias("volume_factor"),
    ).with_columns(
        *[(pl.col(c) * pl.col("price_factor")).alias(f"adj_{c}") for c in PRICE_COLUMNS],
        (pl.col("volume") * pl.col("volume_factor")).alias("adj_volume"),
    )
