"""Forecasting inputs: targets and as-of features on one anchor-indexed dataset (Phase 7).

Availability rule (strict): an observation dated ``d`` of a series with lag ``L`` is usable at
origin ``o`` iff ``d + L <= o``. Each row's origin is the availability date of the anchor's own
observation, so every feature of a row, and the row's realised target, is fixed by the time the
forecast is made. Targets are the anchor's own future observations and are never features.

FRED and BLS values are the latest vintage in the store (see docs/ARCHITECTURE.md). That is
stated in every output that uses them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

import numpy as np
import polars as pl
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from mia.market.adjust import newest_known

TRADING_DAYS = 252
DIRECTION_CUTOFF = date(2022, 1, 1)
Kind = Literal["regression", "direction", "volatility"]

# Lookbacks in observations of the series' own frequency: (short, medium, long).
LOOKBACKS: dict[str, tuple[int, int, int]] = {"D": (1, 5, 21), "M": (1, 3, 6)}


@dataclass(frozen=True)
class TargetSpec:
    code: str
    anchor: str
    kind: Kind
    horizon: int
    covariates: tuple[str, ...]
    description: str


_RATE_COV = ("FRED.DGS2", "FRED.DCOILWTICO", "FRED.VIXCLS")
_OIL_COV = ("FRED.DGS10", "FRED.VIXCLS")
_LABOUR_COV = ("FRED.INDPRO", "FRED.PCEPI", "FRED.UMCSENT", "FRED.VIXCLS")

TARGETS: tuple[TargetSpec, ...] = (
    TargetSpec(
        "dgs10_chg_5d",
        "FRED.DGS10",
        "regression",
        5,
        _RATE_COV,
        "10-year Treasury yield change over the next 5 trading days (percentage points)",
    ),
    TargetSpec(
        "dgs10_chg_21d",
        "FRED.DGS10",
        "regression",
        21,
        _RATE_COV,
        "10-year Treasury yield change over the next 21 trading days (percentage points)",
    ),
    TargetSpec(
        "dgs10_up_5d",
        "FRED.DGS10",
        "direction",
        5,
        _RATE_COV,
        "1 if the 10-year Treasury yield is higher after 5 trading days, else 0",
    ),
    TargetSpec(
        "oil_rvol_5d",
        "FRED.DCOILWTICO",
        "volatility",
        5,
        _OIL_COV,
        "annualised realised volatility of WTI log returns over the next 5 trading days",
    ),
    TargetSpec(
        "unrate_chg_1m",
        "BLS.UNRATE",
        "regression",
        1,
        _LABOUR_COV,
        "change in the unemployment rate over the next month (percentage points)",
    ),
    TargetSpec(
        "unrate_chg_3m",
        "BLS.UNRATE",
        "regression",
        3,
        _LABOUR_COV,
        "change in the unemployment rate over the next 3 months (percentage points)",
    ),
)

TARGET_BY_CODE = {t.code: t for t in TARGETS}


def required_codes() -> list[str]:
    codes: set[str] = set()
    for spec in TARGETS:
        codes.add(spec.anchor)
        codes.update(spec.covariates)
    return sorted(codes)


@dataclass
class Dataset:
    """One row per anchor observation with a known origin, on the anchor's own index."""

    spec: TargetSpec
    obs_dates: list[date]
    origins: list[date]
    names: list[str]
    X: np.ndarray
    y: np.ndarray
    ret: np.ndarray
    hist: dict[str, np.ndarray]
    eligible: np.ndarray
    ar_cols: list[int]
    har_cols: list[int]
    anchor_frequency: str
    lags: dict[str, int]

    def rows(self) -> np.ndarray:
        """Positions with finite features and target."""
        return np.flatnonzero(self.eligible)


async def load_series(session: AsyncSession, codes: list[str]) -> dict[str, pl.DataFrame]:
    """Latest vintage of each series: ``obs_date``, ``value``, ``lag_days``, ``frequency``."""
    rows = (
        (
            await session.execute(
                text(
                    """
                SELECT s.code, s.source_code, s.frequency, s.lag_days,
                       o.obs_date, o.value, o.first_available, o.vintage
                FROM economic_observations o
                JOIN economic_series s ON s.id = o.series_id
                WHERE s.code = ANY(:codes)
                """
                ),
                {"codes": codes},
            )
        )
        .mappings()
        .all()
    )
    schema = {
        "code": pl.Utf8,
        "source_code": pl.Utf8,
        "frequency": pl.Utf8,
        "lag_days": pl.Int64,
        "obs_date": pl.Date,
        "value": pl.Float64,
        "first_available": pl.Datetime("us", "UTC"),
        "vintage": pl.Utf8,
    }
    long = pl.DataFrame([dict(r) for r in rows], schema=schema)
    latest = newest_known(long, ["code", "obs_date"], as_of=None)
    out: dict[str, pl.DataFrame] = {}
    for code in codes:
        frame = latest.filter(pl.col("code") == code).drop_nulls("value").sort("obs_date")
        out[code] = frame.select("obs_date", "value", "lag_days", "frequency")
    return out


def _rolling_sum(x: np.ndarray, window: int) -> np.ndarray:
    """Sum over each trailing window; NaN where the window is incomplete or holds a NaN."""
    out = np.full(len(x), np.nan)
    if len(x) < window:
        return out
    finite = np.isfinite(x)
    cs = np.concatenate([[0.0], np.cumsum(np.where(finite, x, 0.0))])
    cn = np.concatenate([[0], np.cumsum(~finite)])
    idx = np.arange(window - 1, len(x))
    total = cs[idx + 1] - cs[idx + 1 - window]
    bad = cn[idx + 1] - cn[idx + 1 - window]
    out[idx] = np.where(bad == 0, total, np.nan)
    return out


def _shift_diff(v: np.ndarray, lag: int) -> np.ndarray:
    out = np.full(len(v), np.nan)
    if lag < len(v):
        out[lag:] = v[lag:] - v[:-lag]
    return out


def _ewma_variance(ret: np.ndarray, lam: float = 0.94) -> np.ndarray:
    """RiskMetrics EWMA variance; element t uses returns up to and including t."""
    r2 = np.where(np.isfinite(ret), ret, 0.0) ** 2
    out = np.empty(len(ret))
    seed = float(np.mean(r2[:21])) if len(ret) else 0.0
    prev = seed
    for t in range(len(ret)):
        prev = lam * prev + (1.0 - lam) * r2[t]
        out[t] = prev
    return out


def _covariate_features(
    frame: pl.DataFrame, origins: pl.DataFrame, code: str, long_lag: int
) -> dict[str, np.ndarray]:
    """As-of features of one covariate: latest level and change, known at each origin."""
    avail = [
        d + timedelta(days=int(lag))
        for d, lag in zip(frame["obs_date"], frame["lag_days"], strict=True)
    ]
    cov = frame.with_columns(
        pl.Series("avail", avail, dtype=pl.Date),
        (pl.col("value") - pl.col("value").shift(long_lag)).alias("chg"),
    ).select("avail", pl.col("value").alias("lvl"), "chg")
    joined = origins.sort("origin").join_asof(
        cov.sort("avail"), left_on="origin", right_on="avail", strategy="backward"
    )
    joined = joined.sort("row")
    return {
        f"{code}:lvl": joined["lvl"].to_numpy().astype(float),
        f"{code}:chg": joined["chg"].to_numpy().astype(float),
    }


def build_dataset(spec: TargetSpec, series: dict[str, pl.DataFrame]) -> Dataset:
    anchor = series[spec.anchor]
    if anchor.height < 2:
        raise ValueError(f"{spec.anchor} has too few observations")
    freq = str(anchor["frequency"][0])
    short, mid, long_lb = LOOKBACKS[freq]
    dates = anchor["obs_date"].to_list()
    v = anchor["value"].to_numpy().astype(float)
    n = len(v)
    lag_anchor = int(anchor["lag_days"][0])
    origins_list = [d + timedelta(days=lag_anchor) for d in dates]
    origins = pl.DataFrame({"origin": pl.Series(origins_list, dtype=pl.Date), "row": np.arange(n)})

    names: list[str] = ["lvl", f"d{short}", f"d{mid}", f"d{long_lb}"]
    cols: list[np.ndarray] = [
        v,
        _shift_diff(v, short),
        _shift_diff(v, mid),
        _shift_diff(v, long_lb),
    ]

    pos = np.where(v > 0, v, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        ret = np.r_[np.nan, np.diff(np.log(pos))]
    ret_filled = np.where(np.isfinite(ret), ret, 0.0)
    hist: dict[str, np.ndarray] = {}
    if spec.kind == "volatility":
        h = spec.horizon
        r2 = ret**2
        rv5 = np.sqrt(TRADING_DAYS / 5 * _rolling_sum(r2, 5))
        rv21 = np.sqrt(TRADING_DAYS / 21 * _rolling_sum(r2, 21))
        rv_h = np.sqrt(TRADING_DAYS / h * _rolling_sum(r2, h))
        fwd = np.full(n, np.nan)
        rs_h = _rolling_sum(r2, h)
        if n > h:
            fwd[: n - h] = np.sqrt(TRADING_DAYS / h * rs_h[h:])
        ewma_vol = np.sqrt(TRADING_DAYS * _ewma_variance(ret))
        hist.update(
            {
                "rv_h": rv_h,
                "rv5": rv5,
                "rv21": rv21,
                "ewma_vol": ewma_vol,
            }
        )
        names += ["rv5", "rv21"]
        cols += [rv5, rv21]
        y = fwd
    else:
        h = spec.horizon
        y = np.full(n, np.nan)
        if n > h:
            change = v[h:] - v[:-h]
            y[: n - h] = change if spec.kind == "regression" else (change > 0).astype(float)
    ar_cols = [0, 1, 2, 3]
    har_cols = [names.index("rv5"), names.index("rv21")] if spec.kind == "volatility" else []

    for code in spec.covariates:
        feats = _covariate_features(series[code], origins, code, _long_lag(series[code]))
        for key, arr in feats.items():
            names.append(key)
            cols.append(arr)

    X = np.column_stack(cols) if cols else np.empty((n, 0))
    eligible = np.isfinite(X).all(axis=1) & np.isfinite(y)
    hist["ret"] = ret_filled
    return Dataset(
        spec=spec,
        obs_dates=dates,
        origins=origins_list,
        names=names,
        X=X,
        y=y,
        ret=ret_filled,
        hist=hist,
        eligible=eligible,
        ar_cols=ar_cols,
        har_cols=har_cols,
        anchor_frequency=freq,
        lags={c: int(series[c]["lag_days"][0]) for c in (spec.anchor, *spec.covariates)},
    )


def _long_lag(frame: pl.DataFrame) -> int:
    freq = str(frame["frequency"][0])
    return LOOKBACKS[freq][2]


def provenance(series: dict[str, pl.DataFrame], codes: list[str]) -> dict[str, object]:
    out: dict[str, object] = {}
    for code in codes:
        frame = series.get(code)
        if frame is None or frame.height == 0:
            out[code] = {"status": "missing"}
            continue
        out[code] = {
            "first_obs": frame["obs_date"].min().isoformat(),
            "last_obs": frame["obs_date"].max().isoformat(),
            "observations": frame.height,
            "lag_days": int(frame["lag_days"][0]),
            "frequency": str(frame["frequency"][0]),
        }
    return out
