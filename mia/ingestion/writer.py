"""Bitemporal writer for economic observations.

Rules (see docs/DATABASE.md):

* A (series, obs_date, first_available) row is a version. Versions are never updated or deleted.
* A value identical to the latest known version for its date is not written again.
* A changed value with a source-provided vintage is stored as a new version with that vintage.
* A changed value without a vintage is stored as a new version that is available no earlier than
  the time it was first seen (``revision_observed`` is set).
* Writing the same batch twice is a no-op, so runs are idempotent.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from mia.db.models import EconomicObservation, EconomicSeries
from mia.ingestion.types import Observation, SeriesDef

CHUNK_SIZE = 5000
MAX_CONFLICT_EXAMPLES = 20


@dataclass
class WriteStats:
    inserted: int = 0
    unchanged: int = 0
    revisions: int = 0
    conflicts: int = 0
    conflict_examples: list[str] = field(default_factory=list)

    def conflict(self, example: str) -> None:
        self.conflicts += 1
        if len(self.conflict_examples) < MAX_CONFLICT_EXAMPLES:
            self.conflict_examples.append(example)


_SERIES_UPDATE_COLUMNS = (
    "source_code",
    "source_series_id",
    "name",
    "unit",
    "frequency",
    "availability_rule",
    "lag_days",
    "description",
)


async def upsert_series(session: AsyncSession, series: Iterable[SeriesDef]) -> dict[str, uuid.UUID]:
    """Create or update series definitions. Returns a map from series code to row id."""
    by_code: dict[str, SeriesDef] = {}
    for s in series:
        by_code[s.code] = s  # the last definition in a batch wins
    if not by_code:
        return {}
    rows: list[dict[str, Any]] = [
        {
            "id": uuid.uuid4(),
            "code": s.code,
            "source_code": s.source_code,
            "source_series_id": s.source_series_id,
            "name": s.name,
            "unit": s.unit,
            "frequency": s.frequency,
            "availability_rule": s.availability_rule,
            "lag_days": s.lag_days,
            "description": s.description,
        }
        for s in by_code.values()
    ]
    stmt = pg_insert(EconomicSeries).values(rows)
    update_map: dict[str, Any] = {c: stmt.excluded[c] for c in _SERIES_UPDATE_COLUMNS}
    update_map["updated_at"] = func.now()
    stmt = stmt.on_conflict_do_update(index_elements=[EconomicSeries.code], set_=update_map)
    await session.execute(stmt)
    result = await session.execute(
        select(EconomicSeries.code, EconomicSeries.id).where(EconomicSeries.code.in_(list(by_code)))
    )
    return {code: sid for code, sid in result.all()}


@dataclass
class _SeriesState:
    """Known versions per observation date, as (first_available, value) pairs."""

    versions: dict[date, dict[datetime, Decimal]] = field(default_factory=dict)

    def add(self, obs_date: date, first_available: datetime, value: Decimal) -> None:
        self.versions.setdefault(obs_date, {})[first_available] = value

    def known_at(self, obs_date: date, as_of: datetime) -> tuple[datetime, Decimal] | None:
        """The version of ``obs_date`` that was already available at ``as_of``, if any."""
        best: tuple[datetime, Decimal] | None = None
        for fa, value in self.versions.get(obs_date, {}).items():
            if fa <= as_of and (best is None or fa > best[0]):
                best = (fa, value)
        return best


async def _load_state(
    session: AsyncSession, series_id: uuid.UUID, lo: date, hi: date
) -> _SeriesState:
    result = await session.execute(
        select(
            EconomicObservation.obs_date,
            EconomicObservation.first_available,
            EconomicObservation.value,
        ).where(
            EconomicObservation.series_id == series_id,
            EconomicObservation.obs_date >= lo,
            EconomicObservation.obs_date <= hi,
        )
    )
    state = _SeriesState()
    for obs_date, first_available, value in result.all():
        state.add(obs_date, first_available, value)
    return state


async def write_observations(
    session: AsyncSession,
    observations: Iterable[Observation],
    *,
    series_ids: dict[str, uuid.UUID],
    run_id: uuid.UUID,
    ingested_at: datetime,
) -> WriteStats:
    by_series: dict[str, list[Observation]] = defaultdict(list)
    for obs in observations:
        if obs.series_code not in series_ids:
            raise ValueError(f"observation for undeclared series: {obs.series_code}")
        by_series[obs.series_code].append(obs)

    stats = WriteStats()
    rows: list[dict[str, Any]] = []
    for code, items in by_series.items():
        series_id = series_ids[code]
        lo = min(o.obs_date for o in items)
        hi = max(o.obs_date for o in items)
        state = await _load_state(session, series_id, lo, hi)
        items.sort(key=lambda o: (o.obs_date, o.first_available))
        for obs in items:
            # Compare against the value that was known when this version became available, not
            # against the newest value in the store. Replaying a run then reproduces its decisions
            # even though later runs have added newer versions.
            first_available = obs.first_available
            if obs.vintage is None:
                # A value with no publication date is only known from when we first saw it.
                first_available = max(first_available, ingested_at)
            current = state.known_at(obs.obs_date, first_available)
            if current is not None and current[1] == obs.value:
                stats.unchanged += 1
                continue

            revision = obs.revision_observed
            if obs.vintage is None and current is not None:
                revision = True

            key_versions = state.versions.get(obs.obs_date, {})
            if first_available in key_versions:
                if key_versions[first_available] == obs.value:
                    stats.unchanged += 1
                else:
                    stats.conflict(
                        f"{code} {obs.obs_date} available {first_available.isoformat()}: "
                        f"stored {key_versions[first_available]} vs incoming {obs.value}"
                    )
                continue

            state.add(obs.obs_date, first_available, obs.value)
            if revision:
                stats.revisions += 1
            stats.inserted += 1
            rows.append(
                {
                    "id": uuid.uuid4(),
                    "series_id": series_id,
                    "obs_date": obs.obs_date,
                    "value": obs.value,
                    "first_available": first_available,
                    "vintage": obs.vintage,
                    "revision_observed": revision,
                    "run_id": run_id,
                    "ingested_at": ingested_at,
                }
            )

    for start in range(0, len(rows), CHUNK_SIZE):
        await session.execute(pg_insert(EconomicObservation), rows[start : start + CHUNK_SIZE])
    return stats
