from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from mia.market.stock_forecast import HORIZON_MAX, MIN_BARS, fit_walk, forecast


def _dates(n: int) -> list[date]:
    out: list[date] = []
    d = date(2020, 1, 1)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _path(returns: np.ndarray, start: float = 100.0) -> list[float]:
    return list(start * np.exp(np.cumsum(returns)))


def test_insufficient_history_is_reported_not_forecast() -> None:
    dates = _dates(MIN_BARS - 1)
    closes = _path(np.zeros(MIN_BARS - 2))[:0] or _path(np.zeros(MIN_BARS - 1))
    result = forecast(dates, closes)
    assert result["status"] == "insufficient_history"
    assert result["bars_needed"] == MIN_BARS


def test_random_walk_gets_no_directional_call() -> None:
    rng = np.random.default_rng(7)
    returns = rng.normal(0.0, 0.012, 900)
    result = forecast(_dates(900), _path(returns))
    assert result["status"] == "ok"
    assert result["drift_model"] == "zero"
    assert result["direction"]["status"] == "none"
    assert result["horizon"] == HORIZON_MAX
    assert len(result["median"]) == HORIZON_MAX
    assert result["median"] == pytest.approx([result["last_close"]] * HORIZON_MAX)


def test_bands_are_nested_and_bracket_the_median() -> None:
    rng = np.random.default_rng(11)
    result = forecast(_dates(400), _path(rng.normal(0, 0.01, 400)))
    b = result["bands"]
    for h in range(HORIZON_MAX):
        assert (
            b["95"]["low"][h]
            <= b["80"]["low"][h]
            <= result["median"][h]
            <= b["80"]["high"][h]
            <= b["95"]["high"][h]
        )
    assert b["95"]["high"][-1] > b["95"]["high"][0]  # uncertainty grows with horizon


def test_holdout_coverage_is_near_nominal_on_simulated_walk() -> None:
    rng = np.random.default_rng(3)
    result = forecast(_dates(1500), _path(rng.normal(0, 0.015, 1500)))
    coverage = result["evidence"]["holdout_coverage"]
    assert 0.88 <= coverage["95"] <= 1.0
    assert 0.40 <= coverage["50"] <= 0.62


def test_strong_persistent_trend_is_called_up_with_evidence() -> None:
    rng = np.random.default_rng(5)
    returns = 0.003 + rng.normal(0, 0.01, 2500)
    result = forecast(_dates(2500), _path(returns))
    assert result["drift_model"] == "trailing"
    assert result["direction"]["status"] == "call"
    assert result["direction"]["direction"] == "up"
    assert result["evidence"]["directional_test"]["p_value"] < 0.05
    assert result["median"][-1] > result["last_close"]


def test_one_year_of_data_is_too_little_for_a_direction_call() -> None:
    rng = np.random.default_rng(9)
    returns = 0.003 + rng.normal(0, 0.01, 252)
    result = forecast(_dates(252), _path(returns))
    assert result["direction"]["status"] == "none"
    assert "forecasts" in result["direction"]["reason"]


def test_flat_series_forecasts_without_error() -> None:
    # A stream with no price movement has zero random-walk error; it must not divide by zero.
    flat = np.full(MIN_BARS, 100.0)
    assert fit_walk(flat, 5, unit="second")["drift_model"] == "zero"
    out = forecast(_dates(MIN_BARS), list(flat), horizon=5)
    assert out["direction"]["status"] == "none"


def test_bad_inputs_are_rejected() -> None:
    dates = _dates(MIN_BARS)
    closes = _path(np.zeros(MIN_BARS))
    with pytest.raises(ValueError):
        forecast(dates, closes, horizon=0)
    with pytest.raises(ValueError):
        forecast(dates, closes, horizon=HORIZON_MAX + 1)
    with pytest.raises(ValueError):
        forecast(dates[:-1], closes)
    with pytest.raises(ValueError):
        forecast(dates, [-1.0] + closes[1:])


def test_future_dates_skip_weekends() -> None:
    rng = np.random.default_rng(1)
    dates = _dates(300)
    result = forecast(dates, _path(rng.normal(0, 0.01, 300)), horizon=5)
    assert result["dates"][0] > dates[-1].isoformat()
    for d in result["dates"]:
        assert date.fromisoformat(d).weekday() < 5
