"""U.S. Treasury par yield curve and its spreads, as known at an instant.

Tenors come from the ``UST.YC.<tenor>`` series. A spread is reported only when both of its tenors
are observed on the same date, and it is flagged as inverted when the longer tenor yields less.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any

import polars as pl

from mia.market.adjust import newest_known

TENOR_MONTHS: dict[str, float] = {
    "1M": 1,
    "1.5M": 1.5,
    "2M": 2,
    "3M": 3,
    "4M": 4,
    "6M": 6,
    "1Y": 12,
    "2Y": 24,
    "3Y": 36,
    "5Y": 60,
    "7Y": 84,
    "10Y": 120,
    "20Y": 240,
    "30Y": 360,
}

SPREADS: tuple[tuple[str, str, str], ...] = (
    ("10y_2y", "10Y", "2Y"),
    ("10y_3m", "10Y", "3M"),
    ("2y_3m", "2Y", "3M"),
    ("30y_10y", "30Y", "10Y"),
)

PREFIX = "UST.YC."


def _curve_rows(frame: pl.DataFrame, as_of: datetime) -> pl.DataFrame:
    """Newest known version of each tenor on each date, for known tenors only."""
    if frame.is_empty():
        return frame
    yc = frame.filter(
        pl.col("code").str.starts_with(PREFIX) & (pl.col("first_available") <= as_of)
    ).with_columns(pl.col("code").str.strip_prefix(PREFIX).alias("tenor"))
    yc = yc.filter(pl.col("tenor").is_in(list(TENOR_MONTHS)))
    if yc.is_empty():
        return yc
    return newest_known(yc, ["tenor", "obs_date"])


def _by_date(rows: pl.DataFrame) -> dict[date, dict[str, float]]:
    table: dict[date, dict[str, float]] = defaultdict(dict)
    if rows.is_empty():
        return {}
    for row in rows.select(["tenor", "obs_date", "value"]).iter_rows(named=True):
        table[row["obs_date"]][row["tenor"]] = row["value"]
    return dict(table)


def _spreads(levels: dict[str, float]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name, long_t, short_t in SPREADS:
        if long_t in levels and short_t in levels:
            spread = levels[long_t] - levels[short_t]
            out[name] = {"value": spread, "inverted": spread < 0}
    return out


def curve_on(frame: pl.DataFrame, as_of: datetime) -> dict[str, Any]:
    """The latest curve known at ``as_of``. Reports ``no_data`` if no tenor is known."""
    rows = _curve_rows(frame, as_of)
    if rows.is_empty():
        return {"status": "no_data", "as_of": as_of.isoformat(), "date": None, "points": []}
    table = _by_date(rows)
    day = max(table)
    levels = table[day]
    points = [
        {"tenor": t, "months": TENOR_MONTHS[t], "value": levels[t]}
        for t in sorted(levels, key=TENOR_MONTHS.__getitem__)
    ]
    return {
        "status": "ok",
        "as_of": as_of.isoformat(),
        "date": day.isoformat(),
        "points": points,
        "missing_tenors": [t for t in TENOR_MONTHS if t not in levels],
        "spreads": _spreads(levels),
    }


def curve_history(
    frame: pl.DataFrame,
    as_of: datetime,
    start: date | None = None,
    end: date | None = None,
    limit: int = 1000,
) -> list[dict[str, Any]]:
    """Spreads for each date between ``start`` and ``end``, newest first, at most ``limit`` rows."""
    table = _by_date(_curve_rows(frame, as_of))
    out = []
    for day in sorted(table, reverse=True):
        if (start and day < start) or (end and day > end):
            continue
        spreads = _spreads(table[day])
        if not spreads:
            continue
        out.append(
            {
                "date": day.isoformat(),
                **{name: s["value"] for name, s in spreads.items()},
                "inverted": [name for name, s in spreads.items() if s["inverted"]],
            }
        )
        if len(out) >= limit:
            break
    return out
