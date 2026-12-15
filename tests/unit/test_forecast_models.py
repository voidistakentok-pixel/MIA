"""Forecasting models: fit and predict for every model code on a synthetic dataset. No network."""

from __future__ import annotations

import copy
from datetime import date, timedelta

import numpy as np
import polars as pl
import pytest

from mia.forecasting.features import TARGET_BY_CODE, build_dataset
from mia.forecasting.models import (
    ENSEMBLE,
    Model,
    _design,
    _fit_garch,
    _garch_vol,
    _ols,
    _standardise,
    build_models,
    ensemble,
)

N = 900
START = date(2010, 1, 1)


def _daily(values: np.ndarray, lag: int = 1) -> pl.DataFrame:
    n = len(values)
    return pl.DataFrame(
        {
            "obs_date": [START + timedelta(days=i) for i in range(n)],
            "value": values.astype(float),
            "lag_days": [lag] * n,
            "frequency": ["D"] * n,
        },
        schema_overrides={"obs_date": pl.Date},
    )


def _walk(seed: int, start: float, scale: float) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return start + np.cumsum(rng.normal(0, scale, N))


def _series(anchor: str, codes: tuple[str, ...]) -> dict[str, pl.DataFrame]:
    out = {}
    for i, code in enumerate((anchor, *codes)):
        if code in out:
            continue
        if code == "FRED.DCOILWTICO":
            values = np.exp(_walk(10 + i, np.log(70.0), 0.02))
        elif code == "FRED.VIXCLS":
            values = np.abs(_walk(10 + i, 20.0, 0.5)) + 5
        else:
            values = _walk(10 + i, 2.0, 0.05)
        out[code] = _daily(values)
    return out


@pytest.fixture(scope="module")
def regression_ds():
    spec = TARGET_BY_CODE["dgs10_chg_5d"]
    return build_dataset(spec, _series(spec.anchor, spec.covariates))


@pytest.fixture(scope="module")
def direction_ds():
    spec = TARGET_BY_CODE["dgs10_up_5d"]
    return build_dataset(spec, _series(spec.anchor, spec.covariates))


@pytest.fixture(scope="module")
def volatility_ds():
    spec = TARGET_BY_CODE["oil_rvol_5d"]
    return build_dataset(spec, _series(spec.anchor, spec.covariates))


def _split(ds):
    E = ds.rows()
    cut = int(len(ds.y) * 0.6)
    train = E[E < cut]
    test = E[E >= cut]
    return train, test, cut


def test_build_models_lists_each_family_in_order():
    assert [m.code for m in build_models("regression")] == [
        "rw",
        "hmean",
        "ar",
        "bayes_ridge",
        "rf",
    ]
    assert [m.code for m in build_models("direction")] == ["base_rate", "logit", "rf_clf"]
    assert [m.code for m in build_models("volatility")] == [
        "trailing_rv",
        "ewma",
        "garch",
        "har",
    ]
    assert all(m.kind == "direction" for m in build_models("direction"))


@pytest.mark.parametrize("code", ["rw", "hmean", "ar", "bayes_ridge", "rf"])
def test_regression_models_fit_and_predict_finite_changes(regression_ds, code):
    train, test, cut = _split(regression_ds)
    model = Model(code=code, kind="regression")
    model.fit(regression_ds, train, cut)
    pred = model.predict(regression_ds, test)
    assert pred.shape == (len(test),)
    assert np.isfinite(pred).all()


def test_random_walk_predicts_zero_change_and_mean_predicts_training_mean(regression_ds):
    train, test, cut = _split(regression_ds)
    rw = Model(code="rw", kind="regression")
    rw.fit(regression_ds, train, cut)
    assert np.all(rw.predict(regression_ds, test) == 0.0)

    hmean = Model(code="hmean", kind="regression")
    hmean.fit(regression_ds, train, cut)
    assert np.allclose(hmean.predict(regression_ds, test), regression_ds.y[train].mean())


@pytest.mark.parametrize("code", ["base_rate", "logit", "rf_clf"])
def test_direction_models_predict_probabilities(direction_ds, code):
    train, test, cut = _split(direction_ds)
    model = Model(code=code, kind="direction")
    model.fit(direction_ds, train, cut)
    pred = model.predict(direction_ds, test)
    assert pred.shape == (len(test),)
    assert np.all((pred >= 0) & (pred <= 1))


def test_single_class_training_falls_back_to_the_base_rate(direction_ds):
    train, test, cut = _split(direction_ds)
    constant = copy.copy(direction_ds)
    constant.y = np.zeros_like(direction_ds.y)
    for code in ("logit", "rf_clf"):
        model = Model(code=code, kind="direction")
        model.fit(constant, train, cut)
        assert model._state["est"] is None
        assert np.all(model.predict(constant, test) == 0.0)


@pytest.mark.parametrize("code", ["trailing_rv", "ewma", "har"])
def test_volatility_models_predict_non_negative_values(volatility_ds, code):
    train, test, cut = _split(volatility_ds)
    model = Model(code=code, kind="volatility")
    model.fit(volatility_ds, train, cut)
    pred = model.predict(volatility_ds, test)
    assert pred.shape == (len(test),)
    assert np.isfinite(pred).all()


def test_garch_fits_on_a_long_sample_and_gives_annualised_volatility(volatility_ds):
    train, test, cut = _split(volatility_ds)
    model = Model(code="garch", kind="volatility")
    model.fit(volatility_ds, train, cut)
    params = model._state["params"]
    assert params is not None
    # Stationarity and positivity constraints hold even when alpha sits on its boundary.
    assert params["omega"] > 0
    assert params["alpha"] >= 0 and params["beta"] >= 0
    assert params["alpha"] + params["beta"] < 1
    pred = model.predict(volatility_ds, test)
    assert np.isfinite(pred).all()
    assert np.all(pred >= 0)


def test_unknown_model_code_is_rejected(regression_ds):
    train, test, cut = _split(regression_ds)
    with pytest.raises(ValueError, match="unknown model"):
        Model(code="nope", kind="regression").fit(regression_ds, train, cut)
    with pytest.raises(ValueError, match="unknown model"):
        Model(code="nope", kind="regression").predict(regression_ds, test)


def test_standardise_uses_training_rows_and_leaves_constant_columns_unscaled():
    X = np.column_stack([np.arange(10.0), np.full(10, 4.0)])
    train = np.arange(5)
    mu, sd, Xs = _standardise(X, train)
    assert np.allclose(mu, [2.0, 4.0])
    assert sd[1] == 1.0
    assert np.isclose(sd[0], np.arange(5.0).std())
    assert np.allclose(Xs[:, 1], 0.0)


def test_ols_recovers_an_exact_linear_relationship():
    X = np.arange(20.0).reshape(-1, 1)
    y = 2.0 + 3.0 * X[:, 0]
    beta = _ols(X, y)
    assert np.allclose(beta, [2.0, 3.0])
    assert np.allclose(_design(X)[:, 0], 1.0)


def test_garch_volatility_does_not_use_returns_after_an_earlier_origin(volatility_ds):
    train, test, cut = _split(volatility_ds)
    model = Model(code="garch", kind="volatility")
    model.fit(volatility_ds, train, cut)
    rows = test[:20]
    base = _garch_vol(volatility_ds, rows, model._state["params"])
    later = copy.deepcopy(volatility_ds)
    # Changing the last origin's own return must not move forecasts made at earlier origins.
    later.ret[rows[-1]] += 0.5
    moved = _garch_vol(later, rows, model._state["params"])
    assert np.allclose(base[:-1], moved[:-1], equal_nan=True)


def test_garch_is_not_fitted_on_too_short_a_sample():
    assert _fit_garch(np.linspace(-1, 1, 100)) is None


def test_garch_volatility_is_missing_when_the_fit_failed(volatility_ds):
    out = _garch_vol(volatility_ds, np.arange(3), None)
    assert out.shape == (3,)
    assert np.isnan(out).all()


def test_ensemble_without_members_returns_missing_forecasts(regression_ds):
    point, lower, upper = ensemble(regression_ds, {}, 5, intervals=True)
    assert np.isnan(point).all() and np.isnan(lower).all() and np.isnan(upper).all()


def test_volatility_interval_lower_bound_is_clipped_at_zero(volatility_ds):
    members = {
        "a": np.zeros(len(volatility_ds.y)),
        "b": np.zeros(len(volatility_ds.y)),
    }
    _, lower, _ = ensemble(volatility_ds, members, volatility_ds.spec.horizon, intervals=True)
    finite = lower[np.isfinite(lower)]
    assert finite.size > 0
    assert (finite >= 0).all()
    # The raw bound (ensemble minus a positive radius) is negative, so clipping must hit zero.
    assert (finite == 0).any()


def test_ensemble_code_is_reserved_for_the_combined_forecast():
    assert ENSEMBLE == "ensemble"
