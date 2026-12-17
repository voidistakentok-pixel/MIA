"""Overnight lab: causal session signal and gap-safe overnight legs on synthetic 1m bars."""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl

from mia.research.quant_lab.overnight import CANDIDATES, _backtest, _legs, sessions


def _minute(days: list[dt.date], seed: int = 0) -> pl.DataFrame:
    """Regular-session 1m bars (09:30..15:59 ET, UTC-5 in January) for the given weekdays."""
    rng = np.random.default_rng(seed)
    ts: list[int] = []
    px: list[float] = []
    price = 2000.0
    for day in days:
        base = np.datetime64(f"{day.isoformat()}T14:30", "ns").astype(np.int64)
        for m in range(390):
            price *= float(np.exp(rng.normal(0, 3e-4)))
            ts.append(int(base) + m * 60 * 10**9)
            px.append(price)
    arr = np.array(px)
    return pl.DataFrame(
        {
            "ts_event": pl.Series(ts).cast(pl.Datetime("ns", "UTC")),
            "open": arr,
            "high": arr,
            "low": arr,
            "close": arr,
            "volume": pl.Series([100] * len(ts), dtype=pl.UInt64),
            "session": pl.Series([None] * len(ts), dtype=pl.Date),
        }
    )


def _weekdays(start: dt.date, n: int) -> list[dt.date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def test_session_signal_is_causal() -> None:
    days = _weekdays(dt.date(2015, 1, 5), 60)
    full = _minute(days)
    cut = days[40]
    trunc = full.filter(
        pl.col("ts_event")
        < pl.lit(np.datetime64(f"{cut.isoformat()}T00:00", "ns")).cast(pl.Datetime("ns", "UTC"))
    )
    f_full = _legs(sessions(full))
    f_trunc = _legs(sessions(trunc))
    n = f_trunc["date"].size
    for cand in CANDIDATES:
        p_full = _backtest(cand, f_full)[0][:n]
        p_trunc = _backtest(cand, f_trunc)[0]
        assert np.allclose(p_full, p_trunc, equal_nan=True), cand.name


def test_overnight_leg_drops_multi_day_gap() -> None:
    days = _weekdays(dt.date(2015, 1, 5), 12)
    # drop five consecutive weekdays: the overnight leg into the next session spans > 4 days
    kept = days[:4] + days[9:]
    f = _legs(sessions(_minute(kept)))
    gap_idx = kept.index(days[9])
    assert np.isnan(f["overnight"][0][gap_idx])
    for cand in CANDIDATES:
        if cand.leg != "overnight":
            continue
        pos, net = _backtest(cand, f)
        assert pos[gap_idx] == 0.0, cand.name
        assert net[gap_idx] == 0.0, cand.name
