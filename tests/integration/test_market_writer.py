"""Market writer against PostgreSQL. Requires MIA_TEST_DATABASE_URL (disposable database)."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.db.models import (
    Asset,
    CorporateAction,
    DataSourceRegistry,
    IndexMembership,
    IngestionRun,
    MarketPrice,
)
from mia.ingestion.market_writer import write_market
from mia.ingestion.types import ActionRecord, AssetRecord, MembershipRecord, ParseResult, PriceBar
from mia.ingestion.writer import WriteStats
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

SOURCE = "ALPACA"
INGESTED = datetime(2026, 1, 2, tzinfo=UTC)
LATER = datetime(2026, 3, 1, tzinfo=UTC)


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


async def _setup(factory) -> uuid.UUID:
    run_id = uuid.uuid4()
    async with factory() as s:
        s.add(
            DataSourceRegistry(
                id=uuid.uuid4(),
                code=SOURCE,
                name="Alpaca",
                license_status="api_key_required",
                integration_status="implemented",
            )
        )
        s.add(
            IngestionRun(
                id=run_id,
                source_code=SOURCE,
                mode="live",
                status="running",
                started_at=INGESTED,
                options={},
            )
        )
        await s.commit()
    return run_id


async def _write(
    factory, parsed: ParseResult, run_id: uuid.UUID, ingested_at: datetime = INGESTED
) -> WriteStats:
    stats = WriteStats()
    async with factory() as s:
        await write_market(
            s,
            parsed,
            source_code=SOURCE,
            run_id=run_id,
            ingested_at=ingested_at,
            stats=stats,
        )
        await s.commit()
    return stats


def _bar(symbol: str, day: date, close: str, vintage: datetime | None = None) -> PriceBar:
    c = Decimal(close)
    return PriceBar(
        symbol=symbol,
        price_date=day,
        open=c,
        high=c,
        low=c,
        close=c,
        volume=Decimal("1000"),
        first_available=vintage or datetime(day.year, day.month, day.day, tzinfo=UTC),
    )


async def _count(factory, model) -> int:
    async with factory() as s:
        return (await s.execute(select(func.count()).select_from(model))).scalar_one()


async def _assets(factory, symbol: str) -> list[Asset]:
    async with factory() as s:
        return list((await s.execute(select(Asset).where(Asset.symbol == symbol))).scalars())


async def test_price_is_idempotent_and_later_change_is_revision(session_factory):
    run_id = await _setup(session_factory)
    day = date(2025, 3, 3)
    first = ParseResult(prices=[_bar("SPY", day, "500.00")])

    stats = await _write(session_factory, first, run_id)
    assert (stats.inserted, stats.unchanged, stats.revisions) == (1, 0, 0)

    stats = await _write(session_factory, first, run_id)
    assert (stats.inserted, stats.unchanged, stats.conflicts) == (0, 1, 0)

    restated = ParseResult(
        prices=[
            _bar(
                "SPY",
                day,
                "501.00",
                vintage=datetime(2025, 3, 10, tzinfo=UTC),
            )
        ]
    )
    stats = await _write(session_factory, restated, run_id, LATER)
    assert (stats.inserted, stats.revisions, stats.conflicts) == (1, 1, 0)
    assert await _count(session_factory, MarketPrice) == 2


async def test_same_version_with_different_values_is_a_conflict(session_factory):
    run_id = await _setup(session_factory)
    await _write(
        session_factory, ParseResult(prices=[_bar("SPY", date(2025, 3, 3), "500")]), run_id
    )
    stats = await _write(
        session_factory, ParseResult(prices=[_bar("SPY", date(2025, 3, 3), "999")]), run_id
    )
    assert stats.conflicts == 1
    assert stats.inserted == 0
    assert "SPY 2025-03-03" in stats.conflict_examples[0]
    assert await _count(session_factory, MarketPrice) == 1


async def test_placeholder_listing_is_adopted_by_real_listing(session_factory):
    run_id = await _setup(session_factory)
    await _write(session_factory, ParseResult(prices=[_bar("ZZZ", date(2024, 1, 2), "10")]), run_id)
    rows = await _assets(session_factory, "ZZZ")
    assert len(rows) == 1
    placeholder_id = rows[0].id
    assert rows[0].listed_on is None
    assert rows[0].status == "unknown"

    real = AssetRecord(
        symbol="ZZZ",
        asset_class="equity",
        name="Zed Corp",
        currency="USD",
        status="active",
        listed_on=date(2020, 1, 1),
    )
    await _write(session_factory, ParseResult(assets=[real]), run_id)

    rows = await _assets(session_factory, "ZZZ")
    assert len(rows) == 1
    assert rows[0].id == placeholder_id
    assert rows[0].listed_on == date(2020, 1, 1)
    assert rows[0].name == "Zed Corp"
    assert rows[0].status == "active"


async def test_reused_ticker_routes_prices_to_the_listing_covering_each_date(session_factory):
    run_id = await _setup(session_factory)
    old = AssetRecord(
        symbol="OLD",
        asset_class="equity",
        name="Old Co",
        status="delisted",
        listed_on=date(2000, 1, 3),
        delisted_on=date(2010, 6, 30),
    )
    new = AssetRecord(
        symbol="OLD",
        asset_class="equity",
        name="New Co",
        status="active",
        listed_on=date(2015, 1, 5),
    )
    await _write(session_factory, ParseResult(assets=[old, new]), run_id)
    rows = await _assets(session_factory, "OLD")
    assert len(rows) == 2

    parsed = ParseResult(
        prices=[
            _bar("OLD", date(2005, 5, 2), "10"),
            _bar("OLD", date(2020, 5, 4), "20"),
        ]
    )
    stats = await _write(session_factory, parsed, run_id)
    assert stats.inserted == 2

    async with session_factory() as s:
        by_date = {
            p.price_date: p.asset_id for p in (await s.execute(select(MarketPrice))).scalars()
        }
    old_id = next(a.id for a in rows if a.name == "Old Co")
    new_id = next(a.id for a in rows if a.name == "New Co")
    assert by_date[date(2005, 5, 2)] == old_id
    assert by_date[date(2020, 5, 4)] == new_id


async def test_price_in_a_gap_between_listings_fails_the_run(session_factory):
    run_id = await _setup(session_factory)
    await _write(
        session_factory,
        ParseResult(
            assets=[
                AssetRecord(
                    symbol="GAP",
                    asset_class="equity",
                    name="A",
                    listed_on=date(2000, 1, 3),
                    delisted_on=date(2001, 1, 2),
                ),
                AssetRecord(
                    symbol="GAP", asset_class="equity", name="B", listed_on=date(2005, 1, 3)
                ),
            ]
        ),
        run_id,
    )
    with pytest.raises(ValueError, match="no listing covering 2003-06-02"):
        await _write(
            session_factory,
            ParseResult(prices=[_bar("GAP", date(2003, 6, 2), "5")]),
            run_id,
        )


async def test_corrected_action_is_stored_as_a_new_version(session_factory):
    run_id = await _setup(session_factory)
    original = ActionRecord(
        symbol="AAPL",
        action_type="split",
        ex_date=date(2020, 8, 31),
        ratio=Decimal("4"),
        first_available=datetime(2020, 8, 31, tzinfo=UTC),
    )
    await _write(session_factory, ParseResult(actions=[original]), run_id)
    stats = await _write(session_factory, ParseResult(actions=[original]), run_id)
    assert stats.unchanged == 1

    corrected = ActionRecord(
        symbol="AAPL",
        action_type="split",
        ex_date=date(2020, 8, 31),
        ratio=Decimal("4"),
        first_available=datetime(2020, 9, 15, tzinfo=UTC),
    )
    stats = await _write(session_factory, ParseResult(actions=[corrected]), run_id, LATER)
    assert stats.unchanged == 1
    assert stats.inserted == 0

    changed = ActionRecord(
        symbol="AAPL",
        action_type="split",
        ex_date=date(2020, 8, 31),
        ratio=Decimal("3"),
        first_available=datetime(2020, 10, 1, tzinfo=UTC),
    )
    stats = await _write(session_factory, ParseResult(actions=[changed]), run_id, LATER)
    assert (stats.inserted, stats.revisions, stats.conflicts) == (1, 1, 0)
    assert await _count(session_factory, CorporateAction) == 2


async def test_membership_end_date_change_is_a_new_version(session_factory):
    run_id = await _setup(session_factory)
    open_ended = MembershipRecord(
        index_symbol="SPX",
        member_symbol="IBM",
        member_from=date(2000, 1, 3),
        first_available=datetime(2024, 1, 1, tzinfo=UTC),
    )
    stats = await _write(session_factory, ParseResult(memberships=[open_ended]), run_id)
    assert stats.inserted == 1

    stats = await _write(session_factory, ParseResult(memberships=[open_ended]), run_id)
    assert stats.unchanged == 1

    closed = MembershipRecord(
        index_symbol="SPX",
        member_symbol="IBM",
        member_from=date(2000, 1, 3),
        member_to=date(2023, 12, 29),
        first_available=datetime(2024, 3, 1, tzinfo=UTC),
    )
    stats = await _write(session_factory, ParseResult(memberships=[closed]), run_id, LATER)
    assert (stats.inserted, stats.revisions) == (1, 1)
    assert await _count(session_factory, IndexMembership) == 2
