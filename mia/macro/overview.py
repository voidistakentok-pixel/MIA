"""Macro overview: the newest value of each series known at an instant, with its changes.

Pure functions over the frame from ``mia.macro.store``. For a series whose unit is a percentage
(rates, unemployment), the year-on-year movement is a difference in percentage points; for other
units it is a percentage change. A year-ago value is matched to the nearest observation within
half the series' typical spacing, and is reported as absent rather than approximated otherwise.
"""

from __future__ import annotations

import statistics
from datetime import date, datetime
from typing import Any

import polars as pl

from mia.market.adjust import newest_known

MIN_TOLERANCE_DAYS = 3


def _shift_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February in a non-leap year
        return day.replace(year=day.year + years, day=28)


def _median_spacing(dates: list[date]) -> float:
    gaps = [(b - a).days for a, b in zip(dates, dates[1:], strict=False) if (b - a).days > 0]
    return float(statistics.median(gaps)) if gaps else 365.0


def _year_ago(rows: list[dict[str, Any]], last: dict[str, Any]) -> dict[str, Any] | None:
    """The observation nearest one year before ``last``, if it lies within tolerance."""
    dates = [r["obs_date"] for r in rows]
    target = _shift_years(last["obs_date"], -1)
    tolerance = max(MIN_TOLERANCE_DAYS, _median_spacing(dates) / 2)
    best: dict[str, Any] | None = None
    best_gap = float("inf")
    for row in rows:
        if row["obs_date"] >= last["obs_date"]:
            continue
        gap = abs((row["obs_date"] - target).days)
        if gap <= tolerance and gap < best_gap:
            best, best_gap = row, gap
    return best


def _point(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"obs_date": row["obs_date"].isoformat(), "value": row["value"]}


def series_row(rows: list[dict[str, Any]], as_of: datetime) -> dict[str, Any]:
    """Overview for one series. ``rows`` are its newest-known versions, one per observation date."""
    rows = sorted(rows, key=lambda r: r["obs_date"])
    last = rows[-1]
    prev = rows[-2] if len(rows) > 1 else None
    year = _year_ago(rows, last)
    percent_unit = "percent" in (last["unit"] or "").lower()
    value = last["value"]
    yoy_change = value - year["value"] if year else None
    yoy_pct = None
    if year and not percent_unit and year["value"] != 0:
        yoy_pct = value / year["value"] - 1
    return {
        "code": last["code"],
        "name": last["name"],
        "source_code": last["source_code"],
        "unit": last["unit"],
        "frequency": last["frequency"],
        "observations": len(rows),
        "obs_date": last["obs_date"].isoformat(),
        "value": value,
        "first_available": last["first_available"].isoformat(),
        "days_behind_as_of": (as_of.date() - last["obs_date"]).days,
        "versions": last["versions"],
        "revised": last["versions"] > 1,
        "vintage": last["vintage"].isoformat() if last["vintage"] else None,
        "vintage_status": "recorded" if last["vintage"] else "not_recorded",
        "previous": _point(prev),
        "change": value - prev["value"] if prev else None,
        "year_ago": _point(year),
        "yoy_change": yoy_change,
        "yoy_pct": yoy_pct,
        "yoy_basis": "difference" if percent_unit else "percent_change",
    }


def overview(frame: pl.DataFrame, as_of: datetime) -> list[dict[str, Any]]:
    """One row per series with data public at ``as_of``, sorted by code."""
    if frame.is_empty():
        return []
    visible = frame.filter(pl.col("first_available") <= as_of)
    if visible.is_empty():
        return []
    versions = visible.group_by(["code", "obs_date"]).len().rename({"len": "versions"})
    latest = newest_known(visible, ["code", "obs_date"]).join(
        versions, on=["code", "obs_date"], how="left"
    )
    out = []
    for code in latest["code"].unique().sort().to_list():
        rows = latest.filter(pl.col("code") == code).to_dicts()
        out.append(series_row(rows, as_of))
    return out
