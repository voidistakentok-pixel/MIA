"""Event studies: abnormal returns around dated events, with placebo windows as the control.

The model is mean-adjusted (or market-adjusted when a benchmark is given). Event dates must be
known at the time they are used; the caller supplies them and they are never inferred from the
outcome. Results are associations in a historical sample, not causal effects.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import polars as pl
from scipy import stats as sps


@dataclass(frozen=True)
class EventWindowResult:
    event_date: date
    car: float
    t_stat: float
    usable: bool


@dataclass(frozen=True)
class EventStudy:
    n_events: int
    n_usable: int
    mean_car: float
    t_stat: float
    p_value: float
    placebo_mean_car: float
    placebo_p_value: float
    placebo_n: int
    estimation: tuple[int, int]
    window: tuple[int, int]
    model: str
    events: list[EventWindowResult]


def _returns_frame(series: pl.DataFrame, benchmark: pl.DataFrame | None) -> pl.DataFrame:
    frame = series.select(["date", "value"]).sort("date")
    if benchmark is not None:
        bm = benchmark.select(["date", pl.col("value").alias("bench")]).sort("date")
        frame = frame.join(bm, on="date", how="inner")
    return frame


def _car(
    values: np.ndarray,
    bench: np.ndarray | None,
    idx: int,
    estimation: tuple[int, int],
    window: tuple[int, int],
) -> tuple[float, float, bool]:
    """Return (CAR, t-stat, usable) for the event at row ``idx``."""
    e0, e1 = idx + estimation[0], idx + estimation[1]
    w0, w1 = idx + window[0], idx + window[1]
    if e0 < 0 or w0 < 0 or w1 >= len(values) or e1 >= len(values) or e1 - e0 < 20:
        return float("nan"), float("nan"), False
    est = values[e0 : e1 + 1]
    if bench is None:
        mu = est.mean()
        resid_sd = est.std(ddof=1)
        ar = values[w0 : w1 + 1] - mu
    else:
        b = bench[e0 : e1 + 1]
        beta = np.cov(est, b, ddof=1)[0, 1] / np.var(b, ddof=1) if np.var(b, ddof=1) else 0.0
        alpha = est.mean() - beta * b.mean()
        resid = est - (alpha + beta * b)
        resid_sd = resid.std(ddof=2)
        ar = values[w0 : w1 + 1] - (alpha + beta * bench[w0 : w1 + 1])
    if resid_sd == 0 or np.isnan(resid_sd):
        return float("nan"), float("nan"), False
    car = float(ar.sum())
    se = resid_sd * np.sqrt(len(ar))
    return car, car / se, True


def event_study(
    series: pl.DataFrame,
    events: list[date],
    *,
    benchmark: pl.DataFrame | None = None,
    estimation: tuple[int, int] = (-120, -20),
    window: tuple[int, int] = (-1, 1),
    placebo_seed: int = 0,
    placebo_draws: int = 200,
) -> EventStudy:
    """Cumulative abnormal change of ``series`` in ``window`` around each event.

    ``series`` needs columns ``date`` and ``value`` (returns or changes, not levels). Events
    whose windows fall outside the sample, or whose estimation window is too short, are
    excluded and counted as unusable. Placebos are random trading days drawn away from every
    event window, so the reported effect is compared with what ordinary days look like.
    """
    frame = _returns_frame(series, benchmark)
    dates = frame["date"].to_list()
    values = frame["value"].to_numpy().astype(float)
    bench = frame["bench"].to_numpy().astype(float) if benchmark is not None else None
    index_of = {d: i for i, d in enumerate(dates)}
    model = "market-adjusted" if bench is not None else "mean-adjusted"

    results: list[EventWindowResult] = []
    used_idx: list[int] = []
    for ev in sorted(set(events)):
        if ev not in index_of:
            # Snap forward to the next available observation (e.g. a non-trading day).
            later = [i for i, d in enumerate(dates) if d >= ev]
            if not later:
                results.append(EventWindowResult(ev, float("nan"), float("nan"), False))
                continue
            idx = later[0]
        else:
            idx = index_of[ev]
        car, t, ok = _car(values, bench, idx, estimation, window)
        results.append(EventWindowResult(ev, car, t, ok))
        if ok:
            used_idx.append(idx)

    cars = np.array([r.car for r in results if r.usable], dtype=float)
    n_usable = len(cars)
    if n_usable >= 2 and cars.std(ddof=1) > 0:
        t_stat = float(cars.mean() / (cars.std(ddof=1) / np.sqrt(n_usable)))
        p_value = float(2 * sps.t.sf(abs(t_stat), df=n_usable - 1))
        mean_car = float(cars.mean())
    else:
        t_stat = p_value = float("nan")
        mean_car = float(cars.mean()) if n_usable else float("nan")

    # Placebo windows: random dates whose windows do not overlap any real event window.
    rng = np.random.default_rng(placebo_seed)
    forbidden: set[int] = set()
    for i in used_idx:
        forbidden.update(range(i + window[0] - 1, i + window[1] + 2))
    candidates = [
        i
        for i in range(len(values))
        if i not in forbidden and _car(values, bench, i, estimation, window)[2]
    ]
    placebo_cars: list[float] = []
    if candidates and n_usable:
        picks = rng.choice(candidates, size=min(placebo_draws, len(candidates)), replace=False)
        for i in picks:
            car, _, ok = _car(values, bench, int(i), estimation, window)
            if ok:
                placebo_cars.append(car)
    placebo = np.array(placebo_cars)
    placebo_mean = float(placebo.mean()) if placebo.size else float("nan")
    placebo_p = (
        float((np.sum(np.abs(placebo) >= abs(mean_car)) + 1) / (placebo.size + 1))
        if placebo.size and not np.isnan(mean_car)
        else float("nan")
    )
    return EventStudy(
        n_events=len(results),
        n_usable=n_usable,
        mean_car=mean_car,
        t_stat=t_stat,
        p_value=p_value,
        placebo_mean_car=placebo_mean,
        placebo_p_value=placebo_p,
        placebo_n=int(placebo.size),
        estimation=estimation,
        window=window,
        model=model,
        events=results,
    )
