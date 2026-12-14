"""Revision history of macroeconomic observations, as known at an instant.

An observation is revised when more than one version of it is public by ``as_of``. The status of
each series says what evidence exists, so an absence of revisions is never reported as a finding:

- ``revisions_observed``: at least one observation date has more than one stored version.
- ``vintage_history``: the source supplies vintage dates, but no revision has been stored yet.
- ``no_revision_history``: neither revisions nor vintages are stored. Nothing can be said about
  how this series was revised.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import polars as pl


def _status(revised_dates: int, vintage_rows: int) -> str:
    if revised_dates:
        return "revisions_observed"
    if vintage_rows:
        return "vintage_history"
    return "no_revision_history"


def revision_summary(frame: pl.DataFrame, as_of: datetime) -> list[dict[str, Any]]:
    """One row per series: observation counts, revised dates and the revision status."""
    if frame.is_empty():
        return []
    visible = frame.filter(pl.col("first_available") <= as_of)
    if visible.is_empty():
        return []
    per_date = visible.group_by(["code", "obs_date"]).agg(
        pl.len().alias("versions"),
        pl.col("revision_observed").cast(pl.Int64).sum().alias("revision_flags"),
    )
    per_series = (
        per_date.group_by("code")
        .agg(
            pl.len().alias("observation_dates"),
            (pl.col("versions") > 1).sum().alias("revised_dates"),
            pl.col("versions").max().alias("max_versions"),
            pl.col("revision_flags").sum().alias("revision_flags"),
        )
        .join(
            visible.group_by("code").agg(
                pl.col("name").first(),
                pl.col("source_code").first(),
                pl.col("vintage").is_not_null().sum().alias("vintage_rows"),
            ),
            on="code",
        )
        .sort("code")
    )
    out = []
    for row in per_series.to_dicts():
        out.append(
            {
                "code": row["code"],
                "name": row["name"],
                "source_code": row["source_code"],
                "observation_dates": row["observation_dates"],
                "revised_dates": row["revised_dates"],
                "max_versions": row["max_versions"],
                "revision_flags": row["revision_flags"],
                "vintage_rows": row["vintage_rows"],
                "status": _status(row["revised_dates"], row["vintage_rows"]),
            }
        )
    return out


def revision_detail(
    frame: pl.DataFrame, code: str, as_of: datetime, limit: int = 200
) -> dict[str, Any]:
    """Every observation date of one series with more than one version, newest date first."""
    series = frame.filter((pl.col("code") == code) & (pl.col("first_available") <= as_of))
    if series.is_empty():
        return {"code": code, "status": "not_found", "revised": []}
    counts = series.group_by("obs_date").len().filter(pl.col("len") > 1)
    summary = revision_summary(series, as_of)[0]
    revised: list[dict[str, Any]] = []
    if not counts.is_empty():
        dates = counts["obs_date"].sort(descending=True).head(limit).to_list()
        for day in dates:
            versions = (
                series.filter(pl.col("obs_date") == day)
                .sort("first_available")
                .select(["value", "first_available", "vintage", "revision_observed"])
                .to_dicts()
            )
            first, last = versions[0]["value"], versions[-1]["value"]
            revised.append(
                {
                    "obs_date": day.isoformat(),
                    "versions": [
                        {
                            "value": v["value"],
                            "first_available": v["first_available"].isoformat(),
                            "vintage": v["vintage"].isoformat() if v["vintage"] else None,
                            "revision_observed": v["revision_observed"],
                        }
                        for v in versions
                    ],
                    "revision": last - first,
                }
            )
    return {"code": code, "status": summary["status"], "summary": summary, "revised": revised}
