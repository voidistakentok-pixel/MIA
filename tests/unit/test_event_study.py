"""Event study: abnormal returns around dated events on synthetic series. No database."""

from datetime import date, timedelta

import numpy as np
import polars as pl

from mia.research.event_study import _car, _returns_frame, event_study

START = date(2020, 1, 1)


def _frame(values, start=START) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "date": [start + timedelta(days=i) for i in range(len(values))],
            "value": [float(v) for v in values],
        }
    )


def _noise(n: int, seed: int = 1, sd: float = 0.01) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0, sd, n)


def test_event_with_an_injected_jump_has_a_positive_abnormal_return():
    n = 320
    values = _noise(n)
    events_idx = [150, 170, 190, 210, 230]
    for i in events_idx:
        values[i] += 0.05
    events = [START + timedelta(days=i) for i in events_idx]

    study = event_study(_frame(values), events, placebo_draws=100)

    assert study.model == "mean-adjusted"
    assert study.n_events == 5
    assert study.n_usable == 5
    assert study.mean_car > 0.03
    assert study.p_value < 0.05
    assert study.placebo_n > 0
    assert abs(study.placebo_mean_car) < study.mean_car
    assert 0 < study.placebo_p_value <= 1
    assert study.estimation == (-120, -20)
    assert study.window == (-1, 1)


def test_market_adjusted_study_removes_the_benchmark_move():
    n = 320
    bench = _noise(n, seed=7, sd=0.01)
    values = 1.2 * bench + _noise(n, seed=3, sd=0.002)
    events_idx = [150, 170, 190, 210]
    for i in events_idx:
        values[i] += 0.04
    events = [START + timedelta(days=i) for i in events_idx]

    study = event_study(
        _frame(values),
        events,
        benchmark=_frame(bench),
        placebo_draws=50,
    )

    assert study.model == "market-adjusted"
    assert study.n_usable == 4
    assert study.mean_car > 0.02


def test_events_without_room_for_an_estimation_window_are_unusable():
    values = _noise(200)
    events = [START + timedelta(days=5), START + timedelta(days=150)]

    study = event_study(_frame(values), events, placebo_draws=20)

    assert study.n_events == 2
    assert study.n_usable == 1
    early = next(r for r in study.events if r.event_date == events[0])
    assert early.usable is False
    assert np.isnan(early.car)


def test_event_on_a_non_trading_day_snaps_forward_to_the_next_observation():
    n = 320
    values = _noise(n)
    # A Sunday-like gap: the event date is absent from the frame, so the next row is used.
    frame = _frame(values).filter(pl.col("date") != START + timedelta(days=160))
    events = [START + timedelta(days=160)]

    study = event_study(frame, events, placebo_draws=10)

    [result] = study.events
    assert result.usable is True
    assert result.event_date == START + timedelta(days=160)


def test_event_after_the_sample_end_is_reported_as_unusable_and_not_counted():
    values = _noise(320)
    events = [START + timedelta(days=400)]

    study = event_study(_frame(values), events, placebo_draws=10)

    assert study.n_events == 1
    assert study.n_usable == 0
    assert np.isnan(study.mean_car)
    assert np.isnan(study.t_stat)
    assert np.isnan(study.p_value)
    assert study.placebo_n == 0
    assert np.isnan(study.placebo_p_value)


def test_single_usable_event_has_a_mean_but_no_test_statistic():
    values = _noise(320)
    values[180] += 0.05
    events = [START + timedelta(days=180)]

    study = event_study(_frame(values), events, placebo_draws=10)

    assert study.n_usable == 1
    assert np.isclose(study.mean_car, study.events[0].car)
    assert np.isnan(study.t_stat)
    assert np.isnan(study.p_value)


def test_constant_series_gives_no_usable_event():
    values = np.zeros(320)
    events = [START + timedelta(days=180), START + timedelta(days=200)]

    study = event_study(_frame(values), events, placebo_draws=10)

    assert study.n_usable == 0
    assert all(r.usable is False for r in study.events)


def test_car_rejects_windows_that_run_past_either_end_of_the_sample():
    values = _noise(200)
    assert _car(values, None, 199, (-120, -20), (-1, 1))[2] is False
    assert _car(values, None, 0, (-120, -20), (-1, 1))[2] is False
    assert _car(values, None, 150, (-120, -20), (-1, 1))[2] is True


def test_car_sums_the_window_against_the_estimation_mean():
    values = _noise(200)
    values[149:152] += [0.25, 0.5, 0.0]
    mu = values[30:131].mean()  # estimation window for idx 150 is rows 30..130
    expected_car = float((values[149:152] - mu).sum())
    car, t, ok = _car(values, None, 150, (-120, -20), (-1, 1))
    assert ok is True
    assert np.isclose(car, expected_car)
    assert np.isclose(t, expected_car / (values[30:131].std(ddof=1) * np.sqrt(3)))


def test_returns_frame_keeps_only_dates_present_in_the_benchmark():
    series = _frame([1.0, 2.0, 3.0, 4.0])
    bench = _frame([9.0, 8.0])
    joined = _returns_frame(series, bench)
    assert joined.columns == ["date", "value", "bench"]
    assert joined["date"].to_list() == [START, START + timedelta(days=1)]
    assert joined["bench"].to_list() == [9.0, 8.0]
