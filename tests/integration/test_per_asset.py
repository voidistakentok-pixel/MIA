"""Per-listing research against PostgreSQL. Requires MIA_TEST_DATABASE_URL (disposable database).

Stored ALPACA bars and FOMC events feed technical diagnostics and event studies. Events published
after ``as_of`` or after the last bar must never enter a study.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import numpy as np
import pytest
from alembic import command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.db.models import Asset, AssetClass, Exchange, MarketEvent, MarketPrice
from mia.research.per_asset import run_per_asset
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

INGESTED = datetime(2024, 1, 2, tzinfo=UTC)
AS_OF = datetime(2027, 1, 1, tzinfo=UTC)
N_BARS = 160


@pytest.fixture
async def factory(integration_db_url):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


def _business_days(n: int) -> list[date]:
    days, d = [], date(2024, 1, 2)
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def _bars(asset_id, closes, days):
    return [
        MarketPrice(
            asset_id=asset_id,
            price_date=day,
            adjustment="raw",
            open=Decimal(f"{c:.6f}"),
            high=Decimal(f"{c + 0.5:.6f}"),
            low=Decimal(f"{c - 0.5:.6f}"),
            close=Decimal(f"{c:.6f}"),
            volume=Decimal("1000"),
            source_code="ALPACA",
            first_available=INGESTED,
            ingested_at=INGESTED,
        )
        for day, c in zip(days, closes, strict=True)
    ]


def _event(day: date, *, first_available: datetime = INGESTED, n: int = 0) -> MarketEvent:
    return MarketEvent(
        source_code="FED_FOMC",
        external_id=f"fomc-{day.isoformat()}-{n}",
        event_type="fomc_meeting",
        status="confirmed",
        time_precision="day",
        occurred_at=datetime(day.year, day.month, day.day, tzinfo=UTC),
        title="FOMC decision",
        first_available=first_available,
        ingested_at=first_available,
    )


async def _seed(factory) -> None:
    rng = np.random.default_rng(7)
    days = _business_days(N_BARS)
    spy = 400 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, N_BARS)))
    abcd = 50 * np.exp(np.cumsum(rng.normal(0.0002, 0.02, N_BARS)))
    async with factory() as s:
        equity_id = await s.scalar(select(AssetClass.id).where(AssetClass.code == "equity"))
        exchange = Exchange(id=uuid.uuid4(), mic="XNAS", name="Nasdaq")
        s.add(exchange)
        await s.flush()
        spy_id, abcd_id = uuid.uuid4(), uuid.uuid4()
        s.add_all(
            [
                Asset(
                    id=spy_id,
                    asset_class_id=equity_id,
                    exchange_id=exchange.id,
                    symbol="SPY",
                    name="SPDR S&P 500",
                    currency="USD",
                    status="active",
                    listed_on=date(2020, 1, 2),
                ),
                Asset(
                    id=abcd_id,
                    asset_class_id=equity_id,
                    exchange_id=exchange.id,
                    symbol="ABCD",
                    name="Abcd Corp",
                    currency="USD",
                    status="active",
                    listed_on=date(2020, 1, 2),
                ),
            ]
        )
        await s.flush()
        s.add_all(_bars(spy_id, spy, days) + _bars(abcd_id, abcd, days))
        # Eight decisions after the first 70 bars, so every estimation window has data.
        fomc_days = [days[i] for i in range(70, N_BARS - 10, 11)]
        s.add_all(_event(d, n=i) for i, d in enumerate(fomc_days))
        # A decision after the last bar and one published after as_of must both be excluded.
        s.add(_event(date(2030, 1, 29), n=90))
        s.add(_event(days[100], first_available=datetime(2029, 1, 1, tzinfo=UTC), n=91))
        await s.commit()


async def test_empty_database_is_blocked_not_empty_success(factory):
    result = await run_per_asset(factory, as_of=AS_OF)
    assert result["technical"]["status"] == "blocked"
    assert result["event_study"]["status"] == "blocked"
    assert "no ALPACA bars" in result["technical"]["reason"]


async def test_technical_and_event_study_for_every_listing(factory):
    await _seed(factory)
    result = await run_per_asset(factory, as_of=AS_OF)

    technical = result["technical"]
    assert technical["status"] == "computed"
    assert set(technical["listings"]) == {"SPY", "ABCD"}
    spy = technical["listings"]["SPY"]
    assert spy["status"] == "computed"
    assert spy["observations"] == N_BARS
    assert spy["as_of_indicator_date"] == spy["last_date"]
    assert spy["data_hash"]
    assert spy["last_close"] > 0

    study = result["event_study"]
    assert study["status"] == "computed"
    assert study["benchmark"] == "SPY"
    # The 2030 decision and the one published in 2029 are not known at AS_OF.
    assert len(study["event_dates_known"]) == 8
    assert "2030-01-29" not in study["event_dates_known"]

    listings = study["listings"]
    assert set(listings) == {"SPY", "ABCD"}
    # SPY is tested against its own mean, not against itself.
    assert listings["SPY"]["model"] == "mean-adjusted"
    assert listings["ABCD"]["model"] == "market-adjusted"
    for symbol in ("SPY", "ABCD"):
        row = listings[symbol]
        assert row["n_events_listed"] == 8
        assert row["estimation"] == [-60, -10]
        assert row["window"] == [-1, 1]
        assert row["status"] in {"computed", "insufficient_events"}
        assert row["n_usable"] <= row["n_events"] <= 8
        assert len(row["usable_events"]) == row["n_usable"]
        assert row["data_hash"]
        if row["p_value"] is not None:
            assert 0.0 <= row["p_value"] <= 1.0


async def test_listed_p_values_carry_benjamini_hochberg_q_values(factory):
    await _seed(factory)
    result = await run_per_asset(factory, as_of=AS_OF)
    listings = result["event_study"]["listings"]
    tested = [r for r in listings.values() if r["p_value"] is not None]
    for row in tested:
        assert "q_value_bh" in row
        assert row["q_value_bh"] >= row["p_value"] - 1e-12


async def test_no_stored_listing_is_silently_dropped(factory):
    await _seed(factory)
    result = await run_per_asset(factory, as_of=AS_OF)
    assert set(result["technical"]["listings"]) == set(result["event_study"]["listings"])
