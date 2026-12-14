"""Forecasting laboratory on labelled synthetic fixtures: no database, no network."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import polars as pl
import pytest

from mia.forecasting.evaluation import hln_dm, score
from mia.forecasting.features import TARGET_BY_CODE, build_dataset
from mia.forecasting.models import ensemble
from mia.forecasting.runner import GATES, _gate
from mia.forecasting.walkforward import WalkConfig, run_walk_forward


def _daily(start: date, n: int, values: np.ndarray, lag: int = 1) -> pl.DataFrame:
    dates = [start + timedelta(days=i) for i in range(n)]
    return pl.DataFrame(
        {
            "obs_date": dates,
            "value": values.astype(float),
            "lag_days": [lag] * n,
            "frequency": ["D"] * n,
        },
        schema_overrides={"obs_date": pl.Date},
    )


def _ev(dev_n=100, dev_skill=0.1, dev_q=0.01, hold_n=50, hold_skill=0.1, cov=None):
    return {
        "development": {"n": dev_n, "skill": dev_skill, "q_value": dev_q},
        "holdout": {"n": hold_n, "skill": hold_skill, "coverage": cov},
    }


def test_hln_dm_favours_the_better_model_and_is_nan_when_degenerate():
    rng = np.random.default_rng(0)
    d = 0.5 + rng.normal(0, 1, 500)  # benchmark loss exceeds model loss on average
    stat, p = hln_dm(d, horizon=5)
    assert stat > 0 and p < 0.01
    assert np.isnan(hln_dm(np.zeros(100), horizon=1)[0])
    assert np.isnan(hln_dm(d[:5], horizon=1)[0])


def test_gate_passes_only_when_every_condition_holds():
    status, reasons = _gate("ar", "rw", _ev(cov=None), has_intervals=False)
    assert (status, reasons) == ("passed", [])


def test_gate_records_each_failure_reason():
    status, reasons = _gate(
        "ar", "rw", _ev(dev_n=10, dev_skill=-0.1, dev_q=0.5, hold_n=5, hold_skill=0.0), False
    )
    assert status == "failed"
    assert len(reasons) == 5
    assert any("development n=10" in r for r in reasons)
    assert any("q-value" in r for r in reasons)


def test_interval_coverage_is_gated_only_where_intervals_exist():
    lo, hi = GATES["coverage_range"]
    assert _gate("ensemble", "rw", _ev(cov=0.5), has_intervals=True)[0] == "failed"
    assert _gate("ensemble", "rw", _ev(cov=0.5), has_intervals=False)[0] == "passed"
    assert _gate("ensemble", "rw", _ev(cov=(lo + hi) / 2), has_intervals=True)[0] == "passed"


def test_benchmark_is_never_gated_as_a_candidate():
    assert _gate("rw", "rw", _ev(dev_n=0, hold_n=0), False) == ("benchmark", [])


def test_skill_is_relative_to_the_benchmark():
    ds = build_dataset(
        TARGET_BY_CODE["dgs10_chg_5d"],
        {
            "FRED.DGS10": _daily(date(2020, 1, 1), 60, np.linspace(1, 3, 60)),
            "FRED.DGS2": _daily(date(2020, 1, 1), 60, np.ones(60)),
            "FRED.DCOILWTICO": _daily(date(2020, 1, 1), 60, np.ones(60)),
            "FRED.VIXCLS": _daily(date(2020, 1, 1), 60, np.ones(60)),
        },
    )
    bench = np.full(len(ds.y), 1.0)
    perfect = ds.y.copy()
    s = score(ds, perfect, bench, ds.eligible)
    assert s.skill == pytest.approx(1.0)
    assert s.n == int(ds.eligible.sum())


class _Recorder:
    """Stands in for a model: records the training rows of every refit."""

    def __init__(self, code: str):
        self.code = code
        self.fits: list[tuple[np.ndarray, int]] = []

    def fit(self, ds, train, cut):
        self.fits.append((np.asarray(train), cut))

    def predict(self, ds, test):
        return np.zeros(len(test))


def test_walk_forward_never_trains_on_a_target_realised_after_the_origin():
    series = {
        "FRED.DGS10": _daily(date(2010, 1, 1), 900, np.cumsum(np.ones(900)) * 0.01),
        "FRED.DGS2": _daily(date(2010, 1, 1), 900, np.ones(900)),
        "FRED.DCOILWTICO": _daily(date(2010, 1, 1), 900, np.ones(900)),
        "FRED.VIXCLS": _daily(date(2010, 1, 1), 900, np.ones(900)),
    }
    spec = TARGET_BY_CODE["dgs10_chg_5d"]
    ds = build_dataset(spec, series)
    model = _Recorder("m")
    cfg = WalkConfig(block=40, min_train=200)
    run_walk_forward(ds, [model], cfg)
    assert model.fits
    E = set(ds.rows().tolist())
    for train, cut in model.fits:
        assert ((train + spec.horizon) < cut).all()
        assert set(train.tolist()) <= E


def test_ensemble_weights_the_more_accurate_member():
    rng = np.random.default_rng(1)
    n = 400
    series = {
        "FRED.DGS10": _daily(date(2010, 1, 1), n, np.cumsum(rng.normal(0, 0.05, n)) + 2),
        "FRED.DGS2": _daily(date(2010, 1, 1), n, np.ones(n)),
        "FRED.DCOILWTICO": _daily(date(2010, 1, 1), n, np.ones(n)),
        "FRED.VIXCLS": _daily(date(2010, 1, 1), n, np.ones(n)),
    }
    spec = TARGET_BY_CODE["dgs10_chg_5d"]
    ds = build_dataset(spec, series)
    exact = ds.y.copy()
    noisy = ds.y + rng.normal(0, 1.0, len(ds.y))
    point, lo, hi = ensemble(ds, {"exact": exact, "noisy": noisy}, spec.horizon, intervals=True)
    E = ds.rows()
    late = E[E > len(E) // 2]
    assert np.nanmean(np.abs(point[late] - ds.y[late])) < np.nanmean(
        np.abs(noisy[late] - ds.y[late])
    )
    assert np.isfinite(lo[late]).all() and (hi[late] >= lo[late]).all()


def test_ensemble_intervals_are_nan_before_enough_known_errors():
    n = 40
    ds = build_dataset(
        TARGET_BY_CODE["dgs10_chg_5d"],
        {
            "FRED.DGS10": _daily(date(2010, 1, 1), n, np.linspace(1, 2, n)),
            "FRED.DGS2": _daily(date(2010, 1, 1), n, np.ones(n)),
            "FRED.DCOILWTICO": _daily(date(2010, 1, 1), n, np.ones(n)),
            "FRED.VIXCLS": _daily(date(2010, 1, 1), n, np.ones(n)),
        },
    )
    point, lo, hi = ensemble(ds, {"a": ds.y.copy()}, 5, intervals=True)
    assert np.isnan(lo).all() and np.isnan(hi).all()


def test_covariates_are_known_only_after_their_publication_lag():
    """A covariate spike dated d with a 3-day lag may first enter a feature at origin d+3."""
    n = 60
    start = date(2020, 1, 1)
    spike_day = start + timedelta(days=30)
    vix = np.ones(n)
    vix[30:] = 100.0
    series = {
        "FRED.DGS10": _daily(start, n, np.linspace(1, 2, n)),
        "FRED.DGS2": _daily(start, n, np.ones(n)),
        "FRED.DCOILWTICO": _daily(start, n, np.ones(n)),
        "FRED.VIXCLS": _daily(start, n, vix, lag=3),
    }
    ds = build_dataset(TARGET_BY_CODE["dgs10_chg_5d"], series)
    col = ds.names.index("FRED.VIXCLS:lvl")
    for i, origin in enumerate(ds.origins):
        visible = origin >= spike_day + timedelta(days=3)
        assert (ds.X[i, col] == 100.0) == visible, origin
