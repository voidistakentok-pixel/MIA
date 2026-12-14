"""Explorer API against PostgreSQL. Requires MIA_TEST_DATABASE_URL (disposable database)."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.api.app import create_app
from mia.config import Settings
from mia.db.models import (
    Asset,
    AssetClass,
    CorporateAction,
    Exchange,
    IndexMembership,
    MarketPrice,
)
from mia.market.queries import sync_feature_definitions
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

INGESTED = datetime(2026, 1, 2, tzinfo=UTC)
LATER = datetime(2026, 3, 1, tzinfo=UTC)
D1, D2, D3 = date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)


@pytest.fixture
async def env(integration_db_url, tmp_path):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = create_app(Settings(_env_file=None, database_url=integration_db_url, data_dir=tmp_path))
    app.state.engine = engine
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            yield client, factory
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


def _bar(asset_id, day, close, volume, source, fa=INGESTED):
    return MarketPrice(
        asset_id=asset_id,
        price_date=day,
        adjustment="raw",
        open=Decimal(str(close)),
        high=Decimal(str(close)),
        low=Decimal(str(close)),
        close=Decimal(str(close)),
        volume=Decimal(str(volume)),
        source_code=source,
        first_available=fa,
        ingested_at=fa,
    )


def _action(asset_id, action_type, ex, source, *, ratio=None, cash=None, fa=INGESTED):
    return CorporateAction(
        asset_id=asset_id,
        action_type=action_type,
        ex_date=ex,
        ratio=None if ratio is None else Decimal(str(ratio)),
        cash_amount=None if cash is None else Decimal(str(cash)),
        source_code=source,
        first_available=fa,
        ingested_at=fa,
    )


async def _seed(factory) -> dict[str, uuid.UUID]:
    """ABCD: 4:1 split ex 2024-01-04, bars from ALPACA and a manual source.
    OLDCO: delisted listing. IDX: index with ABCD as a member from 2024-01-01."""
    ids = {"abcd": uuid.uuid4(), "oldco": uuid.uuid4(), "idx": uuid.uuid4()}
    async with factory() as s:
        # Migration 0003 seeds the equity and index asset classes; reuse them.
        equity_id = await s.scalar(select(AssetClass.id).where(AssetClass.code == "equity"))
        index_id = await s.scalar(select(AssetClass.id).where(AssetClass.code == "index"))
        xnas = Exchange(id=uuid.uuid4(), mic="XNAS", name="Nasdaq")
        s.add(xnas)
        await s.flush()
        s.add_all(
            [
                Asset(
                    id=ids["abcd"],
                    asset_class_id=equity_id,
                    exchange_id=xnas.id,
                    symbol="ABCD",
                    name="Abcd Corp",
                    currency="USD",
                    status="active",
                    listed_on=date(2020, 1, 2),
                ),
                Asset(
                    id=ids["oldco"],
                    asset_class_id=equity_id,
                    exchange_id=xnas.id,
                    symbol="OLDCO",
                    name="Old Company",
                    currency="USD",
                    status="delisted",
                    listed_on=date(2010, 1, 4),
                    delisted_on=date(2023, 6, 30),
                ),
                Asset(
                    id=ids["idx"],
                    asset_class_id=index_id,
                    symbol="IDX",
                    name="Test Index",
                    status="active",
                ),
            ]
        )
        await s.flush()
        s.add_all(
            [
                _bar(ids["abcd"], D1, 200, 1000, "ALPACA"),
                _bar(ids["abcd"], D2, 100, 500, "ALPACA"),
                _bar(ids["abcd"], D3, 26, 500, "ALPACA"),
                _bar(ids["abcd"], D1, 200, 1000, "MANUAL_PRICES"),
                _action(ids["abcd"], "split", D3, "ALPACA", ratio=4),
                IndexMembership(
                    index_asset_id=ids["idx"],
                    member_asset_id=ids["abcd"],
                    member_from=date(2024, 1, 1),
                    member_to=None,
                    source_code="MANUAL_INDEX",
                    first_available=INGESTED,
                    ingested_at=INGESTED,
                ),
            ]
        )
        await s.commit()
    return ids


async def test_adjusted_and_raw_prices(env):
    client, factory = env
    ids = await _seed(factory)
    url = f"/api/explorer/listings/{ids['abcd']}/prices"

    adjusted = (await client.get(url, params={"source": "ALPACA"})).json()
    assert adjusted["source"] == "ALPACA"
    assert [b["close"] for b in adjusted["bars"]] == pytest.approx([50.0, 25.0, 26.0])
    assert adjusted["bars"][0]["volume"] == pytest.approx(4000.0)

    raw = (await client.get(url, params={"source": "ALPACA", "adjustment": "raw"})).json()
    assert [b["close"] for b in raw["bars"]] == pytest.approx([200.0, 100.0, 26.0])
    assert raw["bars"][0]["price_date"] == "2024-01-02"

    bounded = (
        await client.get(
            url, params={"source": "ALPACA", "start": "2024-01-03", "end": "2024-01-03"}
        )
    ).json()
    assert [b["price_date"] for b in bounded["bars"]] == ["2024-01-03"]


async def test_several_sources_need_an_explicit_choice(env):
    client, factory = env
    ids = await _seed(factory)
    url = f"/api/explorer/listings/{ids['abcd']}/prices"

    response = await client.get(url)
    assert response.status_code == 409
    assert response.json()["detail"]["sources"] == ["ALPACA", "MANUAL_PRICES"]

    sources = (await client.get(f"/api/explorer/listings/{ids['abcd']}/sources")).json()
    assert sources["sources"] == ["ALPACA", "MANUAL_PRICES"]


async def test_as_of_hides_later_knowledge(env):
    client, factory = env
    ids = await _seed(factory)
    url = f"/api/explorer/listings/{ids['abcd']}/prices"

    before_ingest = (
        await client.get(url, params={"source": "ALPACA", "as_of": "2025-01-01T00:00:00Z"})
    ).json()
    assert before_ingest["bars"] == []
    assert before_ingest["source"] == "ALPACA"

    after = (
        await client.get(url, params={"source": "ALPACA", "as_of": "2026-06-01T00:00:00Z"})
    ).json()
    assert [b["close"] for b in after["bars"]] == pytest.approx([50.0, 25.0, 26.0])


async def test_action_known_later_is_not_applied_earlier(env):
    client, factory = env
    ids = await _seed(factory)
    async with factory() as s:
        s.add(_action(ids["abcd"], "cash_dividend", D2, "ALPACA", cash=1, fa=LATER))
        await s.commit()
    url = f"/api/explorer/listings/{ids['abcd']}/actions"

    early = (await client.get(url, params={"as_of": "2026-02-01T00:00:00Z"})).json()
    assert [a["action_type"] for a in early["actions"]] == ["split"]
    late = (await client.get(url, params={"as_of": "2026-06-01T00:00:00Z"})).json()
    assert [a["action_type"] for a in late["actions"]] == ["cash_dividend", "split"]


async def test_disagreeing_sources_conflict_only_when_adjusting(env):
    client, factory = env
    ids = await _seed(factory)
    async with factory() as s:
        s.add(_action(ids["abcd"], "split", D3, "MANUAL_ACTIONS", ratio=2))
        await s.commit()
    url = f"/api/explorer/listings/{ids['abcd']}/prices"

    adjusted = await client.get(url, params={"source": "ALPACA"})
    assert adjusted.status_code == 409
    raw = await client.get(url, params={"source": "ALPACA", "adjustment": "raw"})
    assert raw.status_code == 200
    actions = await client.get(f"/api/explorer/listings/{ids['abcd']}/actions")
    assert actions.status_code == 409


async def test_features_endpoint(env):
    client, factory = env
    ids = await _seed(factory)
    response = await client.get(
        f"/api/explorer/listings/{ids['abcd']}/features",
        params={"source": "ALPACA", "codes": "ret_1d,drawdown"},
    )
    body = response.json()
    assert response.status_code == 200
    assert [f["code"] for f in body["features"]] == ["ret_1d", "drawdown"]
    rows = body["rows"]
    assert [r["price_date"] for r in rows] == ["2024-01-02", "2024-01-03", "2024-01-04"]
    assert rows[0]["ret_1d"] is None
    assert rows[1]["ret_1d"] == pytest.approx(-0.5)
    assert rows[2]["ret_1d"] == pytest.approx(0.04)
    assert rows[2]["drawdown"] == pytest.approx(26.0 / 50.0 - 1.0)


async def test_listing_search_includes_delisted(env):
    client, factory = env
    ids = await _seed(factory)
    by_symbol = (await client.get("/api/explorer/listings", params={"symbol": "ABCD"})).json()
    assert [row["asset_id"] for row in by_symbol["listings"]] == [str(ids["abcd"])]
    by_name = (await client.get("/api/explorer/listings", params={"q": "old"})).json()
    assert [row["status"] for row in by_name["listings"]] == ["delisted"]
    detail = await client.get(f"/api/explorer/listings/{ids['oldco']}")
    assert detail.status_code == 200
    missing = await client.get(f"/api/explorer/listings/{uuid.uuid4()}")
    assert missing.status_code == 404


async def test_index_membership_on_date(env):
    client, factory = env
    ids = await _seed(factory)
    url = f"/api/explorer/indexes/{ids['idx']}/members"
    inside = (await client.get(url, params={"on": "2024-06-03", "source": "MANUAL_INDEX"})).json()
    assert [m["symbol"] for m in inside["members"]] == ["ABCD"]
    before = (await client.get(url, params={"on": "2023-06-03", "source": "MANUAL_INDEX"})).json()
    assert before["members"] == []


async def test_coverage_and_idempotent_feature_sync(env):
    client, factory = env
    await _seed(factory)
    coverage = (await client.get("/api/explorer/coverage")).json()["coverage"]
    alpaca = [c for c in coverage if c["source_code"] == "ALPACA"]
    assert alpaca == [
        {
            "source_code": "ALPACA",
            "asset_class": "equity",
            "listings": 1,
            "bars": 3,
            "first_date": "2024-01-02",
            "last_date": "2024-01-04",
        }
    ]
    async with factory() as s:
        first = await sync_feature_definitions(s)
    async with factory() as s:
        second = await sync_feature_definitions(s)
    assert first == 10
    assert second == 0
