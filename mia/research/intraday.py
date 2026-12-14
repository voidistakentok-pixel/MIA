"""Intraday analytics on regular bars: realized variance, jump share, and a time-of-day profile.

Input is one instrument's bars as a Polars frame with ``ts`` (timezone-aware), ``close`` and
``volume``. Bars must be strictly increasing in time. Returns are taken only within a trading
session, so the overnight gap never enters a session's variance.

Realized variance (RV) is the sum of squared intraday log returns. Bipower variation (BV, Barndorff-
Nielsen and Shephard 2004) uses products of adjacent absolute returns, which are robust to a few
large moves. The gap ``max(RV - BV, 0)`` is the part of variance attributed to jumps. These are
measured statistics, not forecasts or trading signals.

No intraday market data is ingested yet, so these functions are tested on labelled synthetic bars
only. They do not feed the research engine, the agents or the dashboard.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

import numpy as np
import polars as pl

DEFAULT_TZ = "America/New_York"
_BV_SCALE = np.pi / 2  # 1 / mu_1^2, where mu_1 = sqrt(2/pi) is E|Z|
_REQUIRED = ("ts", "close", "volume")


@dataclass(frozen=True)
class SessionStats:
    session: object  # local trading date
    bars: int
    rv: float
    bv: float
    jump_variation: float
    jump_share: float | None  # None when RV is zero: a flat session has no share to report


def validate_bars(bars: pl.DataFrame) -> pl.DataFrame:
    """Reject input that would silently distort the statistics. Returns the frame unchanged."""
    missing = [c for c in _REQUIRED if c not in bars.columns]
    if missing:
        raise ValueError(f"bars are missing columns: {', '.join(missing)}")
    ts_dtype = bars.schema["ts"]
    if not isinstance(ts_dtype, pl.Datetime) or ts_dtype.time_zone is None:
        raise ValueError("ts must be a timezone-aware datetime")
    if bars.height and bars["ts"].null_count():
        raise ValueError("ts contains nulls")
    if bars.height > 1:
        steps = bars["ts"].diff().drop_nulls()
        if not bool((steps > timedelta(0)).all()):
            raise ValueError("ts must be strictly increasing (sorted, no duplicates)")
    close = bars["close"].to_numpy()
    if not np.all(np.isfinite(close)) or np.any(close <= 0):
        raise ValueError("close must be finite and positive")
    volume = bars["volume"].to_numpy()
    if not np.all(np.isfinite(volume)) or np.any(volume < 0):
        raise ValueError("volume must be finite and non-negative")
    return bars


def _sessions(bars: pl.DataFrame, tz: str):
    """Yield (session date, log returns, clock label of each return's end bar), per session.

    Returns never cross a session boundary, so the overnight move is excluded.
    """
    log_close = np.log(bars["close"].to_numpy())
    local = bars["ts"].dt.convert_time_zone(tz)
    dates = local.dt.date().to_numpy()
    clock = local.dt.strftime("%H:%M").to_numpy()
    for session in np.unique(dates):
        idx = np.flatnonzero(dates == session)
        yield session, np.diff(log_close[idx]), clock[idx][1:]


def session_stats(bars: pl.DataFrame, tz: str = DEFAULT_TZ) -> list[SessionStats]:
    """Realized variance, bipower variation and jump share for each session with at least 3 bars.

    Sessions with fewer bars are skipped: two bars give one return, which cannot estimate BV.
    """
    validate_bars(bars)
    out: list[SessionStats] = []
    for session, r, _ in _sessions(bars, tz):
        if r.size < 2:
            continue
        rv = float(np.sum(r * r))
        bv = float(_BV_SCALE * np.sum(np.abs(r[1:]) * np.abs(r[:-1])))
        jump = max(rv - bv, 0.0)
        share = jump / rv if rv > 0 else None
        out.append(SessionStats(session, r.size + 1, rv, bv, jump, share))
    return out


def time_of_day_profile(bars: pl.DataFrame, tz: str = DEFAULT_TZ) -> pl.DataFrame:
    """Mean squared return by clock time, scaled so the average across times is 1.

    A scaled value above 1 means that clock time moves more than the typical clock time. Each return
    is labelled by the bar that ends it, so "09:35" is the 09:30 to 09:35 move.
    """
    validate_bars(bars)
    sq_by_time: dict[str, list[float]] = {}
    for _, r, labels in _sessions(bars, tz):
        for label, value in zip(labels, r * r, strict=True):
            sq_by_time.setdefault(label, []).append(float(value))
    if not sq_by_time:
        return pl.DataFrame(
            schema={
                "time": pl.Utf8,
                "mean_sq_return": pl.Float64,
                "scaled": pl.Float64,
                "sessions": pl.Int64,
            }
        )
    times = sorted(sq_by_time)
    means = [float(np.mean(sq_by_time[t])) for t in times]
    grand = float(np.mean(means))
    return pl.DataFrame(
        {
            "time": times,
            "mean_sq_return": means,
            "scaled": [m / grand if grand > 0 else None for m in means],
            "sessions": [len(sq_by_time[t]) for t in times],
        }
    )
