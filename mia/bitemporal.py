"""Bitemporal availability rules.

Every observation carries two times:

* ``obs_date``: the date the value describes (e.g. the trading day, the reporting period).
* ``first_available``: the first instant the value could have been known to a user.

Backtests must only see values whose ``first_available`` is at or before the decision time.
All ``first_available`` values are timezone-aware UTC instants. Rules err on the late side so
that no value is ever treated as known before it could have been.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Literal

AvailabilityRule = Literal[
    "vintage",  # ALFRED/FRED: the vintage date V is when the value was published.
    "next_day",  # End-of-day data published after the close; known from the next UTC midnight.
    "assumed_lag",  # Fixed lag after obs_date; used when the source gives no publication date.
    "first_seen",  # Unknown publication time; first time this pipeline saw the value.
]
AVAILABILITY_RULES: tuple[AvailabilityRule, ...] = (
    "vintage",
    "next_day",
    "assumed_lag",
    "first_seen",
)


def _midnight_utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def available_at(
    obs_date: date,
    *,
    rule: AvailabilityRule,
    lag_days: int = 0,
    vintage: date | None = None,
    first_seen: datetime,
) -> datetime:
    """Return the instant a value becomes known under ``rule``.

    ``first_seen`` must be timezone-aware. It is used by ``first_seen`` and as the fallback
    when a ``vintage`` rule has no vintage date.
    """
    if first_seen.tzinfo is None:
        raise ValueError("first_seen must be timezone-aware")
    if rule == "vintage":
        if vintage is None:
            return first_seen.astimezone(UTC)
        return _midnight_utc(vintage + timedelta(days=1))
    if rule == "next_day":
        return _midnight_utc(obs_date + timedelta(days=1))
    if rule == "assumed_lag":
        if lag_days < 0:
            raise ValueError("lag_days must be non-negative")
        return _midnight_utc(obs_date + timedelta(days=lag_days))
    if rule == "first_seen":
        return first_seen.astimezone(UTC)
    raise ValueError(f"unknown availability rule: {rule!r}")
