"""Intraday lab: causality, session-break flatness, and 15m aggregation on synthetic bars."""

from __future__ import annotations

from datetime import date

import numpy as np
import polars as pl

from mia.research.quant_lab.intraday import (
    ALL_CANDIDATES,
    BAR_NS,
    _backtest,
    _features,
    _predict,
    to_15m,
)

START_NS = int(np.datetime64("2015-01-05T00:00", "ns").astype(np.int64))


def _bars(
    n_sessions: int = 100, per_session: int = 96, drop: set[int] | None = None, seed: int = 0
):
    rng = np.random.default_rng(seed)
    n = n_sessions * per_session
    idx = np.arange(n)
    keep = np.array([i not in (drop or set()) for i in idx])
    idx = idx[keep]
    ts = START_NS + idx * BAR_NS
    close = 2000.0 * np.exp(np.cumsum(rng.normal(0, 5e-4, n)))[keep]
    volume = rng.integers(100, 1000, idx.size)
    days = (np.datetime64("2015-01-05") + (idx // per_session)).astype("datetime64[D]")
    return pl.DataFrame(
        {
            "ts": pl.Series(ts).cast(pl.Datetime("ns", "UTC")),
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "volume": volume,
            "session": pl.Series(days).cast(pl.Date),
        }
    )


def test_predictions_are_causal() -> None:
    full = _bars()
    cut = 80 * 96
    trunc = full.head(cut)
    f_full = _features(full)
    f_trunc = _features(trunc)
    for cand in ALL_CANDIDATES:
        p_full = _predict(cand, f_full)[:cut]
        p_trunc = _predict(cand, f_trunc)
        assert np.allclose(p_full, p_trunc, equal_nan=True), cand.name


def test_flat_across_session_breaks() -> None:
    bars = _bars(drop={50, 51, 300})
    f = _features(bars)
    for cand in ALL_CANDIDATES:
        pos, net = _backtest(f, _predict(cand, f))
        assert np.all(pos[~f["contig_next"]] == 0.0), cand.name
        assert np.all(np.isfinite(net)), cand.name


def test_to_15m_aggregates_minutes() -> None:
    start = np.datetime64("2015-01-05T22:00", "ns").astype(np.int64)
    n = 30
    ts = start + np.arange(n) * 60 * 10**9
    px = np.arange(1, n + 1, dtype=float)
    minute = pl.DataFrame(
        {
            "ts_event": pl.Series(ts).cast(pl.Datetime("ns", "UTC")),
            "open": px,
            "high": px + 0.5,
            "low": px - 0.5,
            "close": px,
            "volume": np.ones(n, dtype=np.uint64),
            "session": pl.Series([date(2015, 1, 5)] * n).cast(pl.Date),
        }
    )
    b = to_15m(minute).sort("ts")
    assert b.height == 2
    first = b.row(0, named=True)
    assert first["open"] == 1.0 and first["close"] == 15.0 and first["volume"] == 15
    assert first["high"] == 15.5 and first["low"] == 0.5
    assert (b["ts"][1] - b["ts"][0]).total_seconds() == 900
