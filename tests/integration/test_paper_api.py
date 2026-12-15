"""Paper trading API against PostgreSQL. Requires MIA_TEST_DATABASE_URL (disposable database)."""

import uuid
from datetime import date, timedelta

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.api.app import create_app
from mia.config import Settings
from mia.db.models import Asset, AssetClass
from tests.integration.test_database import _alembic
from tests.integration.test_explorer import _bar

pytestmark = pytest.mark.integration


@pytest.fixture
async def stocks(integration_db_url, tmp_path):
    """Fresh schema, app with a test engine; yields (client, session factory, app)."""
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        _env_file=None,
        database_url=integration_db_url,
        data_dir=tmp_path,
        alpaca_key_id=SecretStr("KEY-ID-TEST"),
        alpaca_secret_key=SecretStr("SECRET-TEST"),
    )
    app = create_app(settings)
    app.state.engine = engine
    app.state.settings = settings
    app.state.alpaca_transport = None
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            yield client, factory, app
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


async def _seed(factory, symbol: str, closes: list[float], end: date | None = None) -> None:
    """Daily ALPACA bars ending on `end` (default today), so prices are fresh."""
    end = end or date.today()
    days = [end - timedelta(days=len(closes) - 1 - i) for i in range(len(closes))]
    async with factory() as s:
        equity_id = await s.scalar(select(AssetClass.id).where(AssetClass.code == "equity"))
        asset_id = uuid.uuid4()
        s.add(
            Asset(
                id=asset_id,
                asset_class_id=equity_id,
                symbol=symbol,
                name=f"{symbol} Inc",
                currency="USD",
                status="active",
                listed_on=date(2020, 1, 2),
            )
        )
        await s.flush()
        s.add_all([_bar(asset_id, d, c, 1000, "ALPACA") for d, c in zip(days, closes, strict=True)])
        await s.commit()


async def _account(client, **overrides) -> str:
    body = {"name": "test-acct", "starting_cash": 10000, "fee_bps": 0, **overrides}
    res = await client.post("/api/paper/accounts", json=body)
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def _order(client, account, symbol, side, quantity):
    return await client.post(
        f"/api/paper/accounts/{account}/orders",
        json={"symbol": symbol, "side": side, "quantity": quantity},
    )


async def test_create_and_list_accounts(stocks):
    client, _, _ = stocks
    acct = await _account(client)
    view = (await client.get(f"/api/paper/accounts/{acct}")).json()
    assert view["cash"] == 10000 and view["equity"] == 10000
    assert view["kill_switch"] is False
    listed = (await client.get("/api/paper/accounts")).json()["accounts"]
    assert [a["id"] for a in listed] == [acct]


async def test_duplicate_name_and_bad_input(stocks):
    client, _, _ = stocks
    await _account(client)
    dup = await client.post("/api/paper/accounts", json={"name": "test-acct", "starting_cash": 5})
    assert dup.status_code == 409
    blank = await client.post("/api/paper/accounts", json={"name": "   ", "starting_cash": 5})
    assert blank.status_code == 422
    too_big = await client.post(
        "/api/paper/accounts", json={"name": "x", "max_position_fraction": 1.5}
    )
    assert too_big.status_code == 422


async def test_buy_fills_at_stored_close_and_charges_fee(stocks):
    client, factory, _ = stocks
    await _seed(factory, "ABCD", [10.0, 20.0])
    acct = await _account(client, fee_bps=10)
    res = await _order(client, acct, "abcd", "buy", 100)
    assert res.status_code == 201, res.text
    order = res.json()
    assert order["status"] == "filled"
    assert order["price"] == 20.0 and order["price_source"] == "ALPACA"
    assert order["notional"] == 2000.0
    assert order["fee"] == pytest.approx(2.0)
    view = (await client.get(f"/api/paper/accounts/{acct}")).json()
    assert view["cash"] == pytest.approx(7998.0)
    assert view["positions"][0]["symbol"] == "ABCD"
    assert view["positions"][0]["quantity"] == 100
    assert view["equity"] == pytest.approx(7998.0 + 2000.0)


async def test_position_limit_rejects_and_records(stocks):
    client, factory, _ = stocks
    await _seed(factory, "ABCD", [100.0])
    acct = await _account(client, max_position_fraction=0.25)
    order = (await _order(client, acct, "ABCD", "buy", 50)).json()  # 5000 of 10000 = 50%
    assert order["status"] == "rejected"
    assert "position" in order["reject_reason"]
    view = (await client.get(f"/api/paper/accounts/{acct}")).json()
    assert view["cash"] == 10000 and view["positions"] == []
    assert len(view["orders"]) == 1 and view["orders"][0]["status"] == "rejected"


async def test_sell_all_closes_position_and_books_pnl(stocks):
    client, factory, _ = stocks
    await _seed(factory, "ABCD", [10.0])
    acct = await _account(client, max_position_fraction=1)
    assert (await _order(client, acct, "ABCD", "buy", 500)).json()["status"] == "filled"
    sold = (await _order(client, acct, "ABCD", "sell", 500)).json()
    assert sold["status"] == "filled" and sold["realized_pnl"] == 0.0
    view = (await client.get(f"/api/paper/accounts/{acct}")).json()
    assert view["positions"] == [] and view["cash"] == 10000


async def test_selling_more_than_held_is_refused(stocks):
    client, factory, _ = stocks
    await _seed(factory, "ABCD", [10.0])
    acct = await _account(client, max_position_fraction=1)
    order = (await _order(client, acct, "ABCD", "sell", 1)).json()
    assert order["status"] == "rejected"
    assert "held" in order["reject_reason"] or "shares" in order["reject_reason"]


async def test_kill_switch_blocks_orders_and_is_audited(stocks):
    client, factory, _ = stocks
    await _seed(factory, "ABCD", [10.0])
    acct = await _account(client, max_position_fraction=1)
    on = await client.post(f"/api/paper/accounts/{acct}/kill-switch", json={"enabled": True})
    assert on.status_code == 200 and on.json()["kill_switch"] is True
    blocked = (await _order(client, acct, "ABCD", "buy", 1)).json()
    assert blocked["status"] == "rejected" and "kill switch" in blocked["reject_reason"]
    off = await client.post(f"/api/paper/accounts/{acct}/kill-switch", json={"enabled": False})
    assert off.json()["kill_switch"] is False
    assert (await _order(client, acct, "ABCD", "buy", 1)).json()["status"] == "filled"
    kinds = [e["kind"] for e in (await client.get(f"/api/paper/accounts/{acct}")).json()["events"]]
    assert "kill_switch_on" in kinds and "kill_switch_off" in kinds


async def test_stale_or_missing_prices_are_refused(stocks):
    client, factory, _ = stocks
    await _seed(factory, "OLDD", [10.0], end=date(2020, 1, 2))
    acct = await _account(client, max_position_fraction=1)
    stale = (await _order(client, acct, "OLDD", "buy", 1)).json()
    assert stale["status"] == "rejected" and "stale" in stale["reject_reason"]
    unknown = await _order(client, acct, "NOPE", "buy", 1)
    assert unknown.status_code == 404


async def test_bad_orders_fail_validation(stocks):
    client, factory, _ = stocks
    await _seed(factory, "ABCD", [10.0])
    acct = await _account(client)
    assert (await _order(client, acct, "ABCD", "short", 1)).status_code == 422
    assert (await _order(client, acct, "ABCD", "buy", 0)).status_code == 422
    assert (await _order(client, acct, "ABCD", "buy", 1.1234567)).status_code == 422
    assert (await client.get(f"/api/paper/accounts/{uuid.uuid4()}")).status_code == 404
