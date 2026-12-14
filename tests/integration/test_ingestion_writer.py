"""Bitemporal writer against PostgreSQL. Requires MIA_TEST_DATABASE_URL (disposable database)."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.db.models import EconomicObservation, IngestionRun
from mia.ingestion.types import Observation, SeriesDef
from mia.ingestion.writer import upsert_series, write_observations
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

INGESTED = datetime(2026, 1, 2, tzinfo=UTC)
SERIES = SeriesDef(
    code="FRED.TEST_RATE",
    source_code="FRED",
    source_series_id="TEST_RATE",
    name="Test rate",
    unit="percent",
    frequency="M",
    availability_rule="vintage",
)


@pytest.fixture
async def session_factory(integration_db_url):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


async def _setup(factory):
    run_id = uuid.uuid4()
    async with factory() as s:
        s.add(
            IngestionRun(
                id=run_id,
                source_code="FRED",
                mode="live",
                status="running",
                started_at=INGESTED,
                options={},
            )
        )
        ids = await upsert_series(s, [SERIES])
        await s.commit()
    return run_id, ids


async def _write(factory, observations, run_id, ids, ingested_at=INGESTED):
    async with factory() as s:
        stats = await write_observations(
            s, observations, series_ids=ids, run_id=run_id, ingested_at=ingested_at
        )
        await s.commit()
    return stats


async def _count(factory) -> int:
    async with factory() as s:
        return (await s.execute(select(func.count()).select_from(EconomicObservation))).scalar_one()


def _vintage(obs_date, value, vintage):
    return Observation(
        series_code=SERIES.code,
        obs_date=obs_date,
        value=Decimal(value),
        first_available=datetime(vintage.year, vintage.month, vintage.day, tzinfo=UTC),
        vintage=vintage,
    )


async def test_writer_is_idempotent_and_point_in_time(session_factory):
    run_id, ids = await _setup(session_factory)
    first = [_vintage(date(2025, 1, 1), "1.0", date(2025, 3, 5))]
    later = [_vintage(date(2025, 1, 1), "1.5", date(2025, 4, 1))]

    stats = await _write(session_factory, first, run_id, ids)
    assert (stats.inserted, stats.unchanged, stats.conflicts) == (1, 0, 0)

    stats = await _write(session_factory, later, run_id, ids)
    assert stats.inserted == 1

    # Re-running the first vintage must not insert again, even though a newer value exists.
    stats = await _write(session_factory, first, run_id, ids)
    assert (stats.inserted, stats.unchanged, stats.conflicts) == (0, 1, 0)
    assert await _count(session_factory) == 2


async def test_conflicting_value_for_same_version_is_reported(session_factory):
    run_id, ids = await _setup(session_factory)
    await _write(
        session_factory, [_vintage(date(2025, 1, 1), "1.0", date(2025, 3, 5))], run_id, ids
    )
    stats = await _write(
        session_factory, [_vintage(date(2025, 1, 1), "9.9", date(2025, 3, 5))], run_id, ids
    )
    assert stats.conflicts == 1
    assert stats.inserted == 0
    assert "FRED.TEST_RATE" in stats.conflict_examples[0]


async def test_vintage_less_change_is_recorded_as_revision(session_factory):
    run_id, ids = await _setup(session_factory)
    seen = Observation(
        series_code=SERIES.code,
        obs_date=date(2025, 2, 1),
        value=Decimal("2.0"),
        first_available=INGESTED,
    )
    await _write(session_factory, [seen], run_id, ids)
    changed = Observation(
        series_code=SERIES.code,
        obs_date=date(2025, 2, 1),
        value=Decimal("2.1"),
        first_available=INGESTED,
    )
    later = datetime(2026, 2, 1, tzinfo=UTC)
    stats = await _write(session_factory, [changed], run_id, ids, ingested_at=later)
    assert stats.revisions == 1
    assert stats.inserted == 1
    async with session_factory() as s:
        rows = (
            await s.execute(
                select(EconomicObservation.first_available, EconomicObservation.value)
                .where(EconomicObservation.obs_date == date(2025, 2, 1))
                .order_by(EconomicObservation.first_available)
            )
        ).all()
    assert [r.value for r in rows] == [Decimal("2.0"), Decimal("2.1")]
    assert rows[1].first_available == later
