"""Baseline forecasters, GARCH, and the inverse-error ensemble with split-conformal intervals.

Every model is fitted on purged training rows only (see ``walkforward``) and predicts the rows of
one test block. Output units follow the target: a change for regression, a probability for
direction, an annualised volatility for volatility.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from sklearn.linear_model import BayesianRidge, LogisticRegression

from mia.forecasting.features import TRADING_DAYS, Dataset

ENSEMBLE = "ensemble"
ENSEMBLE_WINDOW = 252
ENSEMBLE_MIN_KNOWN = 30
INTERVAL_LEVEL = 0.90

BENCHMARK: dict[str, str] = {
    "regression": "rw",
    "direction": "base_rate",
    "volatility": "trailing_rv",
}

DESCRIPTIONS: dict[str, str] = {
    "rw": "random walk: zero change (benchmark)",
    "hmean": "expanding historical mean of the target",
    "ar": "direct OLS autoregression on the anchor's own lags",
    "bayes_ridge": "Bayesian ridge regression on anchor and covariate features",
    "rf": "random forest regression on anchor and covariate features",
    "base_rate": "expanding base rate of the outcome (benchmark)",
    "logit": "logistic regression on anchor and covariate features",
    "rf_clf": "random forest classifier on anchor and covariate features",
    "trailing_rv": "trailing realised volatility over the horizon (benchmark)",
    "ewma": "RiskMetrics EWMA volatility, lambda 0.94",
    "garch": "GARCH(1,1) fitted per block on returns known before the block",
    "har": "HAR-style OLS on trailing 5- and 21-day realised volatility",
    ENSEMBLE: "inverse-MSE weighted ensemble of the other models with split-conformal intervals",
}


def _standardise(X: np.ndarray, train: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    mu = X[train].mean(axis=0)
    sd = X[train].std(axis=0)
    sd = np.where(sd > 0, sd, 1.0)
    return mu, sd, (X - mu) / sd


@dataclass
class Model:
    code: str
    kind: str
    _state: dict[str, Any] = field(default_factory=dict)

    def fit(self, ds: Dataset, train: np.ndarray, cut: int) -> None:
        s = self._state
        y = ds.y[train]
        code = self.code
        if code in ("rw", "trailing_rv", "ewma"):
            return
        if code in ("hmean", "base_rate"):
            s["c"] = float(y.mean())
        elif code == "ar":
            s["beta"] = _ols(ds.X[train][:, ds.ar_cols], y)
        elif code == "har":
            s["beta"] = _ols(ds.X[train][:, ds.har_cols], y)
        elif code in ("bayes_ridge", "rf", "logit", "rf_clf"):
            mu, sd, Xs = _standardise(ds.X, train)
            s["mu"], s["sd"] = mu, sd
            if code == "bayes_ridge":
                s["est"] = BayesianRidge().fit(Xs[train], y)
            elif code == "rf":
                s["est"] = RandomForestRegressor(
                    n_estimators=120,
                    min_samples_leaf=20,
                    max_features=0.5,
                    random_state=0,
                    n_jobs=1,
                ).fit(Xs[train], y)
            elif code == "logit":
                if np.unique(y).size < 2:
                    s["est"] = None
                else:
                    s["est"] = LogisticRegression(max_iter=1000).fit(Xs[train], y)
            else:
                if np.unique(y).size < 2:
                    s["est"] = None
                else:
                    s["est"] = RandomForestClassifier(
                        n_estimators=120,
                        min_samples_leaf=20,
                        max_features=0.5,
                        random_state=0,
                        n_jobs=1,
                    ).fit(Xs[train], y)
            if s.get("est") is None:
                s["c"] = float(y.mean())
        elif code == "garch":
            s["params"] = _fit_garch(ds.ret[:cut])
        else:
            raise ValueError(f"unknown model {code}")

    def predict(self, ds: Dataset, rows: np.ndarray) -> np.ndarray:
        s = self._state
        n = len(rows)
        code = self.code
        if code == "rw":
            return np.zeros(n)
        if code == "trailing_rv":
            return ds.hist["rv_h"][rows]
        if code == "ewma":
            return ds.hist["ewma_vol"][rows]
        if code in ("hmean", "base_rate"):
            return np.full(n, s["c"])
        if code == "ar":
            return _design(ds.X[rows][:, ds.ar_cols]) @ s["beta"]
        if code == "har":
            return _design(ds.X[rows][:, ds.har_cols]) @ s["beta"]
        if code in ("bayes_ridge", "rf", "logit", "rf_clf"):
            if s.get("est") is None:
                return np.full(n, s["c"])
            Xs = (ds.X[rows] - s["mu"]) / s["sd"]
            if code in ("logit", "rf_clf"):
                classes = list(s["est"].classes_)
                proba = s["est"].predict_proba(Xs)
                return proba[:, classes.index(1.0)] if 1.0 in classes else np.zeros(n)
            return s["est"].predict(Xs)
        if code == "garch":
            return _garch_vol(ds, rows, s.get("params"))
        raise ValueError(f"unknown model {code}")


def _design(X: np.ndarray) -> np.ndarray:
    return np.column_stack([np.ones(len(X)), X])


def _ols(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    beta, *_ = np.linalg.lstsq(_design(X), y, rcond=None)
    return beta


def _fit_garch(ret_pct_known: np.ndarray) -> dict[str, float] | None:
    """GARCH(1,1) on percent returns; returned parameters are in decimal return units."""
    from arch import arch_model

    series = ret_pct_known[np.isfinite(ret_pct_known)] * 100.0
    if series.size < 250:
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            res = arch_model(series, mean="Zero", vol="GARCH", p=1, q=1, dist="normal").fit(
                disp="off", show_warning=False
            )
    except Exception:  # noqa: BLE001 - a failed fit is recorded as missing predictions
        return None
    p = res.params
    if not np.isfinite(p.values).all():
        return None
    return {
        "omega": float(p["omega"]) / 1e4,
        "alpha": float(p["alpha[1]"]),
        "beta": float(p["beta[1]"]),
    }


def _garch_vol(ds: Dataset, rows: np.ndarray, params: dict[str, float] | None) -> np.ndarray:
    """Annualised h-step average GARCH volatility, using returns known up to each row."""
    if params is None:
        return np.full(len(rows), np.nan)
    omega, alpha, beta = params["omega"], params["alpha"], params["beta"]
    ret = ds.ret
    first, last = int(rows.min()), int(rows.max())
    s2 = np.empty(last + 1)
    # Seed from returns known before the block, never from returns later in it.
    seed = float(np.var(ret[:first])) if first > 0 else 0.0
    s2[0] = max(seed, 1e-12)
    for t in range(1, last + 1):
        s2[t] = omega + alpha * ret[t - 1] ** 2 + beta * s2[t - 1]
    sig_next = omega + alpha * ret[rows] ** 2 + beta * s2[rows]
    h = ds.spec.horizon
    k = np.arange(h)
    p = alpha + beta
    if abs(1.0 - p) < 1e-9:
        base = omega * k
    else:
        base = omega * (1.0 - p**k) / (1.0 - p)
    pw = p**k
    avg = (base[None, :] + pw[None, :] * sig_next[:, None]).mean(axis=1)
    return np.sqrt(TRADING_DAYS * np.maximum(avg, 0.0))


def build_models(kind: str) -> list[Model]:
    codes = {
        "regression": ["rw", "hmean", "ar", "bayes_ridge", "rf"],
        "direction": ["base_rate", "logit", "rf_clf"],
        "volatility": ["trailing_rv", "ewma", "garch", "har"],
    }[kind]
    return [Model(code=c, kind=kind) for c in codes]


def ensemble(
    ds: Dataset,
    members: dict[str, np.ndarray],
    horizon: int,
    *,
    intervals: bool,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Inverse-MSE weighted ensemble over the trailing known errors, with conformal intervals.

    For each row, only rows whose target was realised by that row's origin (``j + h <= i``) enter
    the weights and the interval radius, and only the last ``ENSEMBLE_WINDOW`` of them.
    Returns point, lower and upper arrays on the full dataset index (NaN where not forecast).
    """
    n = len(ds.y)
    point = np.full(n, np.nan)
    lower = np.full(n, np.nan)
    upper = np.full(n, np.nan)
    E = ds.rows()
    if E.size == 0 or not members:
        return point, lower, upper
    names = list(members)
    P = np.column_stack([members[m][E] for m in names])
    yE = ds.y[E]
    ens = np.full(len(E), np.nan)
    radius = np.full(len(E), np.nan)
    known_cut = np.searchsorted(E + horizon, E, side="right")
    finite_all = np.isfinite(P).all(axis=1)
    for k in range(len(E)):
        avail = np.isfinite(P[k])
        if not avail.any():
            continue
        hi = known_cut[k]
        lo = max(0, hi - ENSEMBLE_WINDOW)
        idx = np.arange(lo, hi)
        ok = idx[finite_all[idx]] if idx.size else idx
        if ok.size >= ENSEMBLE_MIN_KNOWN:
            mse = ((P[ok] - yE[ok, None]) ** 2).mean(axis=0)
            w = 1.0 / np.maximum(mse, 1e-12)
        else:
            w = np.ones(len(names))
        w_avail = np.where(avail, w, 0.0)
        ens[k] = float(np.sum(w_avail * np.where(avail, P[k], 0.0)) / w_avail.sum())
        if intervals:
            prior = idx[np.isfinite(ens[idx])] if idx.size else idx
            if prior.size >= ENSEMBLE_MIN_KNOWN:
                resid = np.abs(yE[prior] - ens[prior])
                radius[k] = float(np.quantile(resid, INTERVAL_LEVEL))
    point[E] = ens
    if intervals:
        lower[E] = ens - radius
        upper[E] = ens + radius
        if ds.spec.kind == "volatility":
            lower = np.maximum(lower, 0.0)
    return point, lower, upper
