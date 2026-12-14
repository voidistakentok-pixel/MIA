"""Data-quality checks recorded for every ingestion run.

Checks never repair data. A ``fail`` means a value could not be stored consistently (for example
two different values for the same version); a ``warn`` means the data needs a human look.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from mia.db.models import DataQualityCheck, EconomicObservation
from mia.ingestion.types import SeriesDef
from mia.ingestion.writer import WriteStats

# Days the latest observation may lag the requested end date before the series is flagged stale.
# Generous enough for publication lags; the point is to catch a source that stopped updating.
FRESHNESS_LIMIT_DAYS = {"D": 7, "W": 21, "M": 75, "Q": 150, "A": 400}


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str  # pass, warn, fail
    series_code: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


async def compute_checks(
    session: AsyncSession,
    *,
    series: list[SeriesDef],
    series_ids: dict[str, uuid.UUID],
    stats: WriteStats,
    skipped: dict[str, int],
    end: date,
) -> list[CheckResult]:
    checks: list[CheckResult] = []
    for s in series:
        series_id = series_ids[s.code]
        n, first, last = (
            await session.execute(
                select(
                    func.count(func.distinct(EconomicObservation.obs_date)),
                    func.min(EconomicObservation.obs_date),
                    func.max(EconomicObservation.obs_date),
                ).where(EconomicObservation.series_id == series_id)
            )
        ).one()
        if not n:
            checks.append(CheckResult("coverage", "warn", s.code, {"reason": "no observations"}))
            continue
        checks.append(
            CheckResult(
                "coverage",
                "pass",
                s.code,
                {
                    "distinct_dates": n,
                    "first_obs_date": first.isoformat(),
                    "last_obs_date": last.isoformat(),
                },
            )
        )
        limit = FRESHNESS_LIMIT_DAYS.get(s.frequency)
        if limit is not None:
            age = (end - last).days
            checks.append(
                CheckResult(
                    "freshness",
                    "pass" if age <= limit else "warn",
                    s.code,
                    {
                        "last_obs_date": last.isoformat(),
                        "requested_end": end.isoformat(),
                        "age_days": age,
                        "limit_days": limit,
                    },
                )
            )

    checks.append(
        CheckResult(
            "write_conflicts",
            "fail" if stats.conflicts else "pass",
            None,
            {"count": stats.conflicts, "examples": stats.conflict_examples},
        )
    )
    checks.append(
        CheckResult(
            "revisions_observed",
            "warn" if stats.revisions else "pass",
            None,
            {
                "count": stats.revisions,
                "note": "values changed since an earlier fetch; availability set to first-seen",
            },
        )
    )
    if skipped:
        for reason, count in sorted(skipped.items()):
            checks.append(
                CheckResult("skipped_rows", "warn", None, {"reason": reason, "count": count})
            )
    else:
        checks.append(CheckResult("skipped_rows", "pass", None, {"count": 0}))
    return checks


async def save_checks(
    session: AsyncSession,
    run_id: uuid.UUID,
    checks: list[CheckResult],
    series_ids: dict[str, uuid.UUID],
) -> None:
    for c in checks:
        session.add(
            DataQualityCheck(
                run_id=run_id,
                series_id=series_ids.get(c.series_code) if c.series_code else None,
                check_name=c.name,
                status=c.status,
                detail=c.detail,
            )
        )
    await session.flush()
