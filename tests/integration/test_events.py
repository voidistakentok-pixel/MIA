"""Dated events against PostgreSQL. Requires MIA_TEST_DATABASE_URL (disposable database).

Covers versioning (unchanged, revision, same-version conflict), the CIK asset link (set only when
the CIK maps to exactly one asset) and the API's point-in-time reads.
"""

import uuid
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.api.app import create_app
from mia.config import Settings
from mia.db.models import Asset, DataSourceRegistry, IngestionRun, MarketEvent
from mia.ingestion.event_writer import write_events
from mia.ingestion.market_writer import write_market
from mia.ingestion.types import AssetRecord, EventRecord, ParseResult
from mia.ingestion.writer import WriteStats
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

SOURCE = "SEC_8K"
INGESTED = datetime(2026, 1, 2, tzinfo=UTC)
LATER = datetime(2026, 3, 1, tzinfo=UTC)
ACCESSION = "8-K:0000320193-26-000001"
CIK_AAPL = "0000320193"
CIK_ALPHABET = "0001652044"


@pytest.fixture
async def env(integration_db_url, tmp_path):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(_env_file=None, database_url=integration_db_url, data_dir=tmp_path)
    app = create_app(settings)
    app.state.engine = engine
    app.state.settings = settings
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            yield client, factory
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


async def _run(factory, source: str = SOURCE) -> uuid.UUID:
    run_id = uuid.uuid4()
    async with factory() as s:
        s.add(
            DataSourceRegistry(
                id=uuid.uuid4(),
                code=source,
                name=source,
                license_status="public_domain",
                integration_status="implemented",
            )
        )
        s.add(
            IngestionRun(
                id=run_id,
                source_code=source,
                mode="live",
                status="running",
                started_at=INGESTED,
                options={},
            )
        )
        await s.commit()
    return run_id


def _event(
    title: str = "Item 2.02 Results",
    first_available: datetime = INGESTED,
    occurred_at: datetime = datetime(2026, 1, 30, 21, tzinfo=UTC),
    cik: str | None = CIK_AAPL,
) -> EventRecord:
    return EventRecord(
        external_id=ACCESSION,
        event_type="earnings_release",
        status="confirmed",
        time_precision="instant",
        occurred_at=occurred_at,
        title=title,
        first_available=first_available,
        url="https://www.sec.gov/Archives/edgar/data/320193/x.htm",
        category="2.02",
        cik=cik,
        attributes={"items": ["2.02"]},
    )


async def _write(factory, run_id, events: list[EventRecord], ingested_at=INGESTED) -> WriteStats:
    stats = WriteStats()
    async with factory() as s:
        await write_events(
            s,
            ParseResult(events=events),
            source_code=SOURCE,
            run_id=run_id,
            ingested_at=ingested_at,
            stats=stats,
        )
        await s.commit()
    return stats


async def _row_count(factory) -> int:
    async with factory() as s:
        return (await s.execute(select(func.count()).select_from(MarketEvent))).scalar_one()


async def test_unchanged_revision_and_conflict(env):
    _, factory = env
    run_id = await _run(factory)

    first = await _write(factory, run_id, [_event()])
    assert (first.inserted, first.unchanged, first.revisions, first.conflicts) == (1, 0, 0, 0)

    again = await _write(factory, run_id, [_event()], ingested_at=LATER)
    assert (again.inserted, again.unchanged) == (0, 1)
    assert await _row_count(factory) == 1

    revised = await _write(factory, run_id, [_event(title="Item 2.02 corrected")], LATER)
    assert (revised.inserted, revised.revisions) == (1, 1)
    assert await _row_count(factory) == 2

    clash = await _write(factory, run_id, [_event(title="Different text")], LATER)
    assert clash.conflicts == 1
    assert await _row_count(factory) == 2


async def test_asset_link_only_when_cik_is_unique(env):
    _, factory = env
    run_id = await _run(factory)
    async with factory() as s:
        # GOOGL and GOOG are two listings of one CIK: the link must stay empty.
        await write_market(
            s,
            ParseResult(
                assets=[
                    AssetRecord(
                        symbol="AAPL",
                        asset_class="equity",
                        name="Apple",
                        identifiers={"cik": CIK_AAPL},
                    ),
                    AssetRecord(
                        symbol="GOOGL",
                        asset_class="equity",
                        name="Alphabet A",
                        identifiers={"cik": CIK_ALPHABET},
                    ),
                    AssetRecord(
                        symbol="GOOG",
                        asset_class="equity",
                        name="Alphabet C",
                        identifiers={"cik": CIK_ALPHABET},
                    ),
                ]
            ),
            source_code=SOURCE,
            run_id=run_id,
            ingested_at=INGESTED,
            stats=WriteStats(),
        )
        await s.commit()

    alphabet = replace(_event(cik=CIK_ALPHABET), external_id="8-K:0001652044-26-000002")
    no_cik = replace(_event(cik=None), external_id="8-K:none-26-000003")
    await _write(factory, run_id, [_event(), alphabet, no_cik])

    async with factory() as s:
        aapl_id = (await s.execute(select(Asset.id).where(Asset.symbol == "AAPL"))).scalar_one()
        rows = {r.external_id: r for r in (await s.execute(select(MarketEvent))).scalars()}
    assert rows[ACCESSION].asset_id == aapl_id
    assert rows["8-K:0001652044-26-000002"].asset_id is None
    assert rows["8-K:none-26-000003"].asset_id is None


async def test_api_as_of_and_history(env):
    client, factory = env
    run_id = await _run(factory)
    await _write(factory, run_id, [_event()])
    await _write(
        factory,
        run_id,
        [_event(title="Item 2.02 corrected", occurred_at=datetime(2026, 2, 27, 21, tzinfo=UTC))],
        LATER,
    )

    before_revision = await client.get("/api/events", params={"as_of": "2026-02-01T00:00:00+00:00"})
    assert before_revision.status_code == 200
    (old,) = before_revision.json()
    assert old["title"] == "Item 2.02 Results"
    assert old["occurred_at"].startswith("2026-01-30")

    current = (await client.get("/api/events")).json()
    assert [e["title"] for e in current] == ["Item 2.02 corrected"]
    assert current[0]["occurred_at"].startswith("2026-02-27")

    in_window = await client.get("/api/events", params={"from": "2026-02-01", "to": "2026-02-28"})
    assert len(in_window.json()) == 1
    out_of_window = await client.get("/api/events", params={"to": "2026-01-31"})
    assert out_of_window.json() == []

    by_cik = await client.get("/api/events", params={"cik": CIK_AAPL})
    assert len(by_cik.json()) == 1
    assert (await client.get("/api/events", params={"cik": "123"})).status_code == 422
    assert (
        await client.get("/api/events", params={"as_of": "2026-02-01T00:00:00"})
    ).status_code == 422

    history = (
        await client.get(
            "/api/events/history", params={"source_code": SOURCE, "external_id": ACCESSION}
        )
    ).json()
    assert [h["title"] for h in history] == ["Item 2.02 Results", "Item 2.02 corrected"]
    missing = await client.get(
        "/api/events/history", params={"source_code": SOURCE, "external_id": "nope"}
    )
    assert missing.status_code == 404
