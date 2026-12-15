"""Historical analog loader against PostgreSQL (MIA_TEST_DATABASE_URL, disposable database).

The bars are synthetic. The test checks that the SQL runs, that only raw closes known at the
question's time are used, and that a bar first published later is ignored.
"""

import math
import random
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.agents.retrieval import LOADERS
from mia.db.models import Asset, AssetClass, IngestionRun, MarketPrice
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

RUN = uuid.uuid4()
INGESTED = datetime(2024, 1, 1, tzinfo=UTC)
START = date(2020, 1, 1)


def _returns() -> list[float]:
    rng = random.Random(11)
    returns = [rng.gauss(0, 0.01) for _ in range(120)]
    returns[100:120] = returns[30:50]  # the latest window repeats an earlier one
    return returns


@pytest.fixture
async def session_factory(integration_db_url):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s:
            s.add(
                IngestionRun(
                    id=RUN,
                    source_code="TEST_PRICES",
                    mode="live",
                    status="succeeded",
                    started_at=INGESTED,
                    options={},
                )
            )
            equity_id = await s.scalar(select(AssetClass.id).where(AssetClass.code == "equity"))
            asset_id = uuid.uuid4()
            s.add(
                Asset(
                    id=asset_id,
                    asset_class_id=equity_id,
                    symbol="SPY",
                    name="Synthetic index tracker",
                    currency="USD",
                    status="active",
                )
            )
            close = 100.0
            for i, r in enumerate(_returns()):
                if i:
                    close *= math.exp(r)
                day = START + timedelta(days=i)
                s.add(
                    MarketPrice(
                        asset_id=asset_id,
                        price_date=day,
                        adjustment="raw",
                        open=Decimal(str(round(close, 6))),
                        high=Decimal(str(round(close, 6))),
                        low=Decimal(str(round(close, 6))),
                        close=Decimal(str(round(close, 6))),
                        source_code="TEST_PRICES",
                        first_available=datetime(day.year, day.month, day.day, tzinfo=UTC),
                        run_id=RUN,
                        ingested_at=INGESTED,
                    )
                )
            await s.commit()
        yield factory
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


async def test_analog_loader_returns_the_repeated_window_as_evidence(session_factory):
    known_at = datetime(2020, 1, 1, tzinfo=UTC) + timedelta(days=119)
    async with session_factory() as s:
        items, gaps = await LOADERS["historical_analog"](s, known_at)
    assert gaps == []
    assert len(items) == 3
    best = items[0]
    assert best.kind == "historical_analog"
    assert best.key == f"historical_analog:SPY-{(START + timedelta(days=49)).isoformat()}"
    assert best.values["rank"] == 1
    # Prices are stored to six decimals, so a repeated window is equal only to that precision.
    assert best.values["distance"] == pytest.approx(0.0, abs=1e-4)


async def test_analog_loader_ignores_bars_first_published_after_known_at(session_factory):
    # Bars up to day 80 are visible. An analog must end by day 60 so its 20-day outcome is also
    # visible, and the repeated window at days 100-119 is not yet known, so it cannot match.
    known_at = datetime(2020, 1, 1, tzinfo=UTC) + timedelta(days=80)
    async with session_factory() as s:
        items, gaps = await LOADERS["historical_analog"](s, known_at)
    assert gaps == []
    assert items, "analogs should still form from the visible history"
    latest_allowed = (START + timedelta(days=60)).isoformat()
    assert all(i.values["obs_date"] <= latest_allowed for i in items)
    assert all(i.values["forward_return_pct"] is not None for i in items)


async def test_analog_loader_reports_a_gap_when_no_prices_are_known(session_factory):
    known_at = datetime(2019, 1, 1, tzinfo=UTC)
    async with session_factory() as s:
        items, gaps = await LOADERS["historical_analog"](s, known_at)
    assert items == []
    assert gaps and "historical analog" in gaps[0]
