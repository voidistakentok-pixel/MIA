import numpy as np
import pytest

from mia.market.indicators import (
    atr,
    bollinger,
    ema,
    historical_volatility,
    macd,
    rolling_vwap,
    rsi,
    sma,
)


def test_sma_is_trailing_and_nan_before_window():
    out = sma([1, 2, 3, 4, 5], 3)
    assert np.isnan(out[:2]).all()
    assert out[2:].tolist() == [2.0, 3.0, 4.0]


def test_ema_matches_hand_calculation():
    # alpha = 2 / (3 + 1) = 0.5; seed is mean(1, 2, 3) = 2 at index 2.
    out = ema([1, 2, 3, 4, 5], 3)
    assert np.isnan(out[:2]).all()
    assert out[2:].tolist() == pytest.approx([2.0, 3.0, 4.0])


def test_rsi_is_100_on_rising_and_0_on_falling_series():
    up = rsi(np.arange(1.0, 40.0), 14)
    down = rsi(np.arange(40.0, 1.0, -1.0), 14)
    assert np.isnan(up[:14]).all()
    assert np.allclose(up[14:], 100.0)
    assert np.allclose(down[14:], 0.0)


def test_rsi_flat_series_is_50_and_bounded():
    assert np.allclose(rsi(np.full(30, 10.0), 14)[14:], 50.0)
    rng = np.random.default_rng(0)
    values = rsi(100 + np.cumsum(rng.normal(size=500)), 14)
    valid = values[~np.isnan(values)]
    assert valid.min() >= 0.0 and valid.max() <= 100.0


def test_macd_is_zero_on_constant_series_and_warms_up_at_slow_window():
    out = macd(np.full(60, 5.0), fast=3, slow=6, signal=3)
    assert np.isnan(out["macd"][:5]).all()
    assert np.allclose(out["macd"][5:], 0.0)
    # The signal line needs signal - 1 more bars, so the histogram starts at index 7.
    assert np.isnan(out["histogram"][:7]).all()
    assert np.allclose(out["histogram"][7:], 0.0)


def test_macd_rejects_inverted_windows():
    with pytest.raises(ValueError):
        macd(np.arange(50.0), fast=26, slow=12)


def test_bollinger_collapses_to_mean_on_constant_series():
    out = bollinger(np.full(25, 7.0), n=20, k=2.0)
    assert np.allclose(out["middle"][19:], 7.0)
    assert np.allclose(out["upper"][19:], 7.0)
    assert np.allclose(out["lower"][19:], 7.0)


def test_bollinger_bands_use_population_standard_deviation():
    out = bollinger([1.0, 3.0], n=2, k=1.0)
    # Mean 2, population sd 1.
    assert out["upper"][1] == pytest.approx(3.0)
    assert out["lower"][1] == pytest.approx(1.0)


def test_atr_on_constant_range_is_the_range():
    n = 30
    high = np.full(n, 102.0)
    low = np.full(n, 100.0)
    close = np.full(n, 101.0)
    out = atr(high, low, close, 14)
    assert np.isnan(out[:13]).all()
    assert np.allclose(out[13:], 2.0)


def test_atr_includes_overnight_gaps():
    # Previous close 10, next bar opens and trades 20-22: true range is 12, not 2.
    out = atr([11.0, 22.0], [9.0, 20.0], [10.0, 21.0], 2)
    assert out[1] == pytest.approx((2.0 + 12.0) / 2)


def test_historical_volatility_is_zero_for_constant_growth():
    close = 100 * 1.01 ** np.arange(60)
    out = historical_volatility(close, 20)
    assert np.isnan(out[:20]).all()
    assert np.allclose(out[20:], 0.0, atol=1e-12)


def test_historical_volatility_is_annualised():
    rng = np.random.default_rng(1)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 400)))
    out = historical_volatility(close, 20)
    returns = np.diff(np.log(close))
    expected = returns[-20:].std(ddof=1) * np.sqrt(252)
    assert out[-1] == pytest.approx(expected)


def test_historical_volatility_rejects_non_positive_prices():
    with pytest.raises(ValueError):
        historical_volatility([1.0, 0.0, 2.0], 2)


def test_rolling_vwap_weights_by_volume():
    high = [10.0, 20.0]
    low = [10.0, 20.0]
    close = [10.0, 20.0]
    volume = [1.0, 3.0]
    out = rolling_vwap(high, low, close, volume, 2)
    assert out[1] == pytest.approx((10 * 1 + 20 * 3) / 4)


def test_rolling_vwap_is_nan_without_volume():
    out = rolling_vwap([1.0, 1.0], [1.0, 1.0], [1.0, 1.0], [0.0, 0.0], 2)
    assert np.isnan(out[1])


def test_indicators_reject_non_finite_input():
    with pytest.raises(ValueError):
        sma([1.0, np.nan, 3.0], 2)
    with pytest.raises(ValueError):
        sma(np.ones((2, 2)), 2)
