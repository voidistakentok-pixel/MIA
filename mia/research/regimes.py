"""Regime models: diagonal Gaussian mixture and diagonal Gaussian HMM, fit by EM in numpy.

The HMM is a MAP estimate: a Dirichlet pseudo-count on transitions keeps regimes from
collapsing into one-step flickers. It is not a full Bayesian posterior over parameters.
Regimes are descriptive labels for historical periods. They are not forecasts, and they are
only as good as the inputs; BIC compares model sizes on the same data.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import polars as pl
from numpy.typing import NDArray
from scipy.special import logsumexp

from mia.research.cross_asset import _series
from mia.research.stats import kmeans_labels

Array = NDArray[np.float64]
LOG2PI = np.log(2 * np.pi)


def _standardise(X: Array) -> tuple[Array, Array, Array]:
    mu = X.mean(axis=0)
    sd = X.std(axis=0)
    sd = np.where(sd == 0, 1.0, sd)
    return (X - mu) / sd, mu, sd


def _log_gauss_diag(X: Array, means: Array, variances: Array) -> Array:
    """Log density of each row of X under each diagonal Gaussian. Shape (T, K)."""
    diff = X[:, None, :] - means[None, :, :]
    return -0.5 * np.sum(diff**2 / variances[None] + np.log(variances[None]) + LOG2PI, axis=2)


@dataclass
class GaussianMixture:
    weights: Array
    means: Array
    variances: Array
    loglik: float
    n: int
    k: int
    d: int
    responsibilities: Array = field(repr=False)

    @property
    def bic(self) -> float:
        params = self.k * 2 * self.d + (self.k - 1)
        return -2 * self.loglik + params * np.log(self.n)

    @property
    def labels(self) -> Array:
        return np.argmax(self.responsibilities, axis=1)


def fit_gmm(
    X: Array,
    k: int,
    *,
    n_iter: int = 300,
    tol: float = 1e-7,
    seed: int = 0,
    var_floor: float = 1e-4,
) -> GaussianMixture:
    """EM for a diagonal Gaussian mixture. Input must be finite; rows are not dropped here."""
    Z, _, _ = _standardise(np.asarray(X, dtype=float))
    n, d = Z.shape
    labels = kmeans_labels(Z, k, seed=seed)
    resp = np.zeros((n, k))
    resp[np.arange(n), labels] = 1.0
    prev = -np.inf
    weights = means = variances = np.empty(0)
    loglik = -np.inf
    for _ in range(n_iter):
        nk = resp.sum(axis=0) + 1e-12
        weights = nk / n
        means = (resp.T @ Z) / nk[:, None]
        variances = np.maximum((resp.T @ (Z**2)) / nk[:, None] - means**2, var_floor)
        log_joint = np.log(weights)[None] + _log_gauss_diag(Z, means, variances)
        norm = logsumexp(log_joint, axis=1)
        loglik = float(norm.sum())
        resp = np.exp(log_joint - norm[:, None])
        if abs(loglik - prev) < tol * max(1.0, abs(loglik)):
            break
        prev = loglik
    return GaussianMixture(weights, means, variances, loglik, n, k, d, resp)


@dataclass
class HiddenMarkovModel:
    start: Array
    transition: Array
    means: Array
    variances: Array
    loglik: float
    n: int
    k: int
    d: int
    smoothed: Array = field(repr=False)
    path: Array = field(repr=False)

    @property
    def bic(self) -> float:
        params = self.k * 2 * self.d + (self.k - 1) + self.k * (self.k - 1)
        return -2 * self.loglik + params * np.log(self.n)


def _forward_backward(logB: Array, logA: Array, logpi: Array) -> tuple[Array, Array, Array]:
    T, K = logB.shape
    la = np.empty((T, K))
    la[0] = logpi + logB[0]
    for t in range(1, T):
        la[t] = logB[t] + logsumexp(la[t - 1][:, None] + logA, axis=0)
    lb = np.zeros((T, K))
    for t in range(T - 2, -1, -1):
        lb[t] = logsumexp(logA + (logB[t + 1] + lb[t + 1])[None, :], axis=1)
    log_gamma = la + lb
    gamma = np.exp(log_gamma - logsumexp(log_gamma, axis=1)[:, None])
    return la, lb, gamma


def _viterbi(logB: Array, logA: Array, logpi: Array) -> Array:
    T, K = logB.shape
    delta = np.empty((T, K))
    back = np.zeros((T, K), dtype=np.int64)
    delta[0] = logpi + logB[0]
    for t in range(1, T):
        cand = delta[t - 1][:, None] + logA
        back[t] = np.argmax(cand, axis=0)
        delta[t] = logB[t] + np.max(cand, axis=0)
    path = np.empty(T, dtype=np.int64)
    path[-1] = int(np.argmax(delta[-1]))
    for t in range(T - 2, -1, -1):
        path[t] = back[t + 1, path[t + 1]]
    return path


def _m_step(
    Z: Array, gamma: Array, xi_sum: Array | None, prior: float, var_floor: float
) -> tuple[Array, Array, Array, Array]:
    k = gamma.shape[1]
    start = gamma[0] + 1e-6
    start /= start.sum()
    nk = gamma.sum(axis=0) + 1e-12
    means = (gamma.T @ Z) / nk[:, None]
    variances = np.maximum((gamma.T @ (Z**2)) / nk[:, None] - means**2, var_floor)
    if xi_sum is None:
        transition = np.full((k, k), 1.0 / k)
    else:
        counts = xi_sum + prior
        transition = counts / counts.sum(axis=1, keepdims=True)
    return start, transition, means, variances


def _hmm_em(
    Z: Array, gamma0: Array, *, n_iter: int, tol: float, prior: float, var_floor: float
) -> tuple[Array, Array, Array, Array, float, Array, Array]:
    """Baum-Welch from initial posteriors. E-step gives gamma and xi under the same parameters."""
    start, transition, means, variances = _m_step(Z, gamma0, None, prior, var_floor)
    prev = -np.inf
    for _ in range(n_iter):
        logB = _log_gauss_diag(Z, means, variances)
        logA = np.log(transition)
        la, lb, gamma = _forward_backward(logB, logA, np.log(start))
        loglik = float(logsumexp(la[-1]))
        log_xi = la[:-1, :, None] + logA[None] + (logB[1:] + lb[1:])[:, None, :]
        log_xi -= logsumexp(log_xi, axis=(1, 2))[:, None, None]
        xi_sum = np.exp(log_xi).sum(axis=0)
        start, transition, means, variances = _m_step(Z, gamma, xi_sum, prior, var_floor)
        if abs(loglik - prev) < tol * max(1.0, abs(loglik)):
            break
        prev = loglik
    logB = _log_gauss_diag(Z, means, variances)
    la, lb, gamma = _forward_backward(logB, np.log(transition), np.log(start))
    loglik = float(logsumexp(la[-1]))
    path = _viterbi(logB, np.log(transition), np.log(start))
    return start, transition, means, variances, loglik, gamma, path


def fit_hmm(
    X: Array,
    k: int,
    *,
    n_iter: int = 200,
    tol: float = 1e-6,
    seed: int = 0,
    restarts: int = 3,
    transition_prior: float = 1.0,
    var_floor: float = 1e-3,
) -> HiddenMarkovModel:
    """Baum-Welch with a Dirichlet pseudo-count on transitions; best of restarts by likelihood."""
    Z, _, _ = _standardise(np.asarray(X, dtype=float))
    n, d = Z.shape
    best: HiddenMarkovModel | None = None
    for r in range(restarts):
        labels = kmeans_labels(Z, k, seed=seed + r)
        gamma0 = np.full((n, k), 1e-3)
        gamma0[np.arange(n), labels] = 1.0
        gamma0 /= gamma0.sum(axis=1, keepdims=True)
        start, transition, means, variances, loglik, smoothed, path = _hmm_em(
            Z, gamma0, n_iter=n_iter, tol=tol, prior=transition_prior, var_floor=var_floor
        )
        candidate = HiddenMarkovModel(
            start=start,
            transition=transition,
            means=means,
            variances=variances,
            loglik=loglik,
            n=n,
            k=k,
            d=d,
            smoothed=smoothed,
            path=path,
        )
        if best is None or candidate.loglik > best.loglik:
            best = candidate
    if best is None:
        raise ValueError("restarts must be at least 1")
    return best


HMM_FEATURES = ("log_vix", "hy_oas", "usd_20d_log_change")
RULE_INFLATION_HIGH = 3.0
RULE_INFLATION_LOW = 1.0
SAHM_TRIGGER = 0.5


def stress_features(panel: pl.DataFrame) -> pl.DataFrame:
    """Daily feature frame: log VIX, HY OAS level, 20-day log change of the broad dollar."""
    vix = (
        _series(panel, "FRED.VIXCLS")
        .filter(pl.col("value") > 0)
        .with_columns(pl.col("value").log().alias("log_vix"))
        .select(["date", "log_vix"])
    )
    hy = _series(panel, "FRED.BAMLH0A0HYM2").rename({"value": "hy_oas"})
    usd = (
        _series(panel, "FRED.DTWEXBGS")
        .filter(pl.col("value") > 0)
        .with_columns(
            (pl.col("value").log() - pl.col("value").log().shift(20)).alias("usd_20d_log_change")
        )
        .select(["date", "usd_20d_log_change"])
    )
    return (
        vix.join(hy, on="date", how="inner")
        .join(usd, on="date", how="inner")
        .drop_nulls()
        .sort("date")
    )


def fit_stress_regimes(panel: pl.DataFrame, ks: tuple[int, ...] = (2, 3)) -> dict[str, object]:
    """Fit the HMM for each k, choose by BIC, and label states by mean log VIX.

    These are full-sample smoothed states. They use future observations, so they describe the
    past. They are not a real-time signal and must not be backtested as one.
    """
    feats = stress_features(panel)
    X = feats.select(list(HMM_FEATURES)).to_numpy().astype(float)
    fits = {k: fit_hmm(X, k, restarts=3) for k in ks}
    best_k = min(fits, key=lambda k: fits[k].bic)
    model = fits[best_k]
    # Stress composite: standardised state means of log VIX and HY OAS, summed and ascending.
    order = np.argsort(model.means[:, 0] + model.means[:, 1])
    names = {2: ["calm", "stress"], 3: ["calm", "transition", "stress"]}.get(best_k)
    if names is None:
        names = [f"state_{i}" for i in range(best_k)]
    rank_of = {int(s): i for i, s in enumerate(order)}
    labels = [names[rank_of[int(s)]] for s in model.path]
    rows = []
    for i, d in enumerate(feats["date"].to_list()):
        state = int(model.path[i])
        rows.append(
            {
                "date": d.isoformat(),
                "label": labels[i],
                "probability": float(model.smoothed[i, state]),
            }
        )
    summary = []
    for s in order:
        mask = np.array([lab == names[rank_of[int(s)]] for lab in labels])
        raw = X[mask]
        self_prob = float(model.transition[int(s), int(s)])
        summary.append(
            {
                "label": names[rank_of[int(s)]],
                "days": int(mask.sum()),
                "share": float(mask.mean()),
                "mean": {
                    name: float(v) for name, v in zip(HMM_FEATURES, raw.mean(axis=0), strict=True)
                },
                "expected_duration_days": float(1.0 / max(1e-9, 1.0 - self_prob)),
            }
        )
    return {
        "model": "gaussian_hmm_v1",
        "warning": (
            "Full-sample smoothed states use future observations. "
            "Retrospective description only; not a real-time or tradable signal."
        ),
        "features": list(HMM_FEATURES),
        "k_by_bic": {str(k): float(v.bic) for k, v in fits.items()},
        "chosen_k": int(best_k),
        "start": feats["date"][0].isoformat(),
        "end": feats["date"][-1].isoformat(),
        "states": summary,
        "rows": rows,
    }


def macro_rule_regimes(cpi_nsa: pl.DataFrame, unrate: pl.DataFrame) -> dict[str, object]:
    """Transparent monthly rules. Thresholds are fixed and reported; no fitting is involved.

    Inflation band from CPI year-on-year: high above 3.0%, low below 1.0%, otherwise moderate.
    Labour: the Sahm indicator (3-month average unemployment minus its 12-month low, of 3-month
    averages, lagged) at 0.5 or above.
    """
    cpi = cpi_nsa.sort("date").with_columns(
        ((pl.col("value") / pl.col("value").shift(12) - 1) * 100).alias("cpi_yoy")
    )
    ur = unrate.sort("date").with_columns(pl.col("value").rolling_mean(3).alias("ur3"))
    ur = ur.with_columns((pl.col("ur3") - pl.col("ur3").shift(1).rolling_min(12)).alias("sahm"))
    joined = cpi.select(["date", "cpi_yoy"]).join(
        ur.select(["date", "sahm"]), on="date", how="inner"
    )
    joined = joined.drop_nulls().sort("date")
    rows = []
    for rec in joined.iter_rows(named=True):
        y = rec["cpi_yoy"]
        band = (
            "high" if y > RULE_INFLATION_HIGH else ("low" if y < RULE_INFLATION_LOW else "moderate")
        )
        rows.append(
            {
                "date": rec["date"].isoformat(),
                "inflation_band": band,
                "cpi_yoy": float(y),
                "sahm": float(rec["sahm"]),
                "labour": "sahm_triggered" if rec["sahm"] >= SAHM_TRIGGER else "no_trigger",
            }
        )
    return {
        "model": "macro_rules_v1",
        "thresholds": {
            "inflation_high_pct": RULE_INFLATION_HIGH,
            "inflation_low_pct": RULE_INFLATION_LOW,
            "sahm_trigger": SAHM_TRIGGER,
        },
        "rows": rows,
    }
