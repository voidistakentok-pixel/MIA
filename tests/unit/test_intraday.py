"""Intraday analytics on SYNTHETIC bars only. No intraday market data is ingested in this project.

Every fixture here is generated in the test with a fixed seed, so each expected value is known.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import polars as pl
import pytest

from mia.research.intraday import session_stats, time_of_day_profile, validate_bars

NY = ZoneInfo("America/New_York")


def _bars(closes_by_day, start_hour=9, start_minute=30, step_minutes=5, volume=100.0):
    """Build bars for consecutive weekdays from ``closes_by_day``: a list of close lists."""
    ts, close, vol = [], [], []
    day = datetime(2024, 3, 4)  # a Monday
    for closes in closes_by_day:
        base = day.replace(hour=start_hour, minute=start_minute, tzinfo=NY)
        for k, c in enumerate(closes):
            ts.append(base + timedelta(minutes=step_minutes * k))
            close.append(float(c))
            vol.append(volume)
        day += timedelta(days=1)
    return pl.DataFrame(
        {
            "ts": pl.Series(ts, dtype=pl.Datetime("us", "America/New_York")),
            "close": close,
            "volume": vol,
        }
    )


def _prices_from_returns(start, returns):
    path = start * np.exp(np.cumsum(np.concatenate([[0.0], returns])))
    return path.tolist()


def test_known_returns_give_known_rv_and_bv():
    # SYNTHETIC: three log returns in one session, chosen so the arithmetic is exact.
    r = np.array([0.01, -0.02, 0.005])
    stats = session_stats(_bars([_prices_from_returns(100.0, r)]))
    assert len(stats) == 1
    s = stats[0]
    assert s.bars == 4
    assert s.rv == pytest.approx(float(np.sum(r * r)))
    expected_bv = (np.pi / 2) * (abs(r[0] * r[1]) + abs(r[1] * r[2]))
    assert s.bv == pytest.approx(expected_bv)


def test_flat_session_has_zero_variance_and_no_jump_share():
    stats = session_stats(_bars([[50.0] * 10]))
    assert stats[0].rv == 0.0
    assert stats[0].bv == 0.0
    assert stats[0].jump_share is None


def test_single_large_move_is_attributed_to_jumps():
    # SYNTHETIC: small Gaussian noise (sd 0.1%) with one 5% jump in the middle of the session.
    rng = np.random.default_rng(7)
    noise = rng.normal(0.0, 0.001, 77)
    with_jump = noise.copy()
    with_jump[40] += 0.05
    calm = session_stats(_bars([_prices_from_returns(100.0, noise)]))[0]
    jumpy = session_stats(_bars([_prices_from_returns(100.0, with_jump)]))[0]
    assert calm.jump_share is not None and calm.jump_share < 0.2
    assert jumpy.jump_share is not None and jumpy.jump_share > 0.8
    assert jumpy.jump_variation == pytest.approx(max(jumpy.rv - jumpy.bv, 0.0))


def test_overnight_gap_is_excluded_from_each_session():
    # SYNTHETIC: each day is flat, but the price gaps 10% overnight. A session must not see the gap.
    stats = session_stats(_bars([[100.0] * 6, [110.0] * 6]))
    assert [s.rv for s in stats] == [0.0, 0.0]


def test_sessions_with_too_few_bars_are_skipped():
    stats = session_stats(_bars([[100.0, 101.0], [100.0, 101.0, 100.5, 101.5]]))
    assert len(stats) == 1
    assert stats[0].bars == 4


def test_time_of_day_profile_shows_the_open_is_busier():
    # SYNTHETIC: returns are larger in the first three bars of each day than afterwards.
    rng = np.random.default_rng(11)
    days = []
    for _ in range(20):
        scale = np.array([0.004, 0.004, 0.004] + [0.001] * 9)
        r = rng.normal(0.0, 1.0, 12) * scale
        days.append(_prices_from_returns(100.0, r))
    profile = time_of_day_profile(_bars(days))
    assert profile.height == 12  # 12 returns per day, each labelled by its clock time
    scaled = dict(zip(profile["time"].to_list(), profile["scaled"].to_list(), strict=True))
    assert scaled["09:35"] > scaled["10:00"]
    assert profile["sessions"].to_list() == [20] * 12
    assert float(np.mean(profile["scaled"].to_numpy())) == pytest.approx(1.0)


def test_empty_profile_is_an_empty_frame_not_zeros():
    profile = time_of_day_profile(_bars([[100.0]]))
    assert profile.height == 0


@pytest.mark.parametrize(
    "bad, message",
    [
        (lambda df: df.drop("volume"), "missing columns"),
        (lambda df: df.with_columns(pl.col("ts").dt.replace_time_zone(None)), "timezone-aware"),
        (lambda df: pl.concat([df, df.head(1)]), "strictly increasing"),
        (lambda df: df.with_columns(close=pl.lit(0.0)), "positive"),
        (lambda df: df.with_columns(volume=pl.lit(-1.0)), "non-negative"),
    ],
)
def test_invalid_bars_are_rejected(bad, message):
    good = _bars([[100.0, 101.0, 100.5]])
    with pytest.raises(ValueError, match=message):
        validate_bars(bad(good))


def test_unsorted_bars_are_rejected():
    good = _bars([[100.0, 101.0, 100.5]])
    with pytest.raises(ValueError, match="strictly increasing"):
        validate_bars(good.reverse())
