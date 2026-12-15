"""Stock chart API against PostgreSQL, with Alpaca replaced by a mock transport.

Requires MIA_TEST_DATABASE_URL (disposable database).
"""

import json
import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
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


def _routes(handler):
    """Mock Alpaca: records each request and answers with handler(request)."""
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return httpx.MockTransport(respond), seen


async def _seed_equity(factory, symbol: str, closes: list[float], source="ALPACA") -> uuid.UUID:
    asset_id = uuid.uuid4()
    start = date(2024, 1, 1)
    days = []
    d = start
    while len(days) < len(closes):
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    async with factory() as s:
        equity_id = await s.scalar(select(AssetClass.id).where(AssetClass.code == "equity"))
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
        s.add_all(
            [
                _bar(asset_id, day, close, 1000, source)
                for day, close in zip(days, closes, strict=True)
            ]
        )
        await s.commit()
    return asset_id


async def test_symbols_lists_equities_with_history(stocks):
    client, factory, _ = stocks
    await _seed_equity(factory, "ABCD", [10.0, 11.0, 12.0])
    body = (await client.get("/api/stocks/symbols")).json()
    assert [s["symbol"] for s in body["symbols"]] == ["ABCD"]
    assert body["symbols"][0]["first_date"] == "2024-01-01"


async def test_history_is_adjusted_and_bounded(stocks):
    client, factory, _ = stocks
    await _seed_equity(factory, "ABCD", [10.0, 11.0, 12.0])
    body = (await client.get("/api/stocks/ABCD/history", params={"start": "2024-01-02"})).json()
    assert body["source"] == "ALPACA"
    assert [b["close"] for b in body["bars"]] == [11.0, 12.0]


async def test_unknown_or_bad_symbols(stocks):
    client, _, _ = stocks
    assert (await client.get("/api/stocks/NOPE/history")).status_code == 404
    assert (await client.get("/api/stocks/bad%20symbol/history")).status_code == 422


async def test_forecast_reports_insufficient_history(stocks):
    client, factory, _ = stocks
    await _seed_equity(factory, "ABCD", [10.0, 11.0, 12.0])
    body = (await client.get("/api/stocks/ABCD/forecast")).json()
    assert body["status"] == "insufficient_history"
    assert body["bars"] == 3


async def test_forecast_with_enough_history(stocks):
    client, factory, _ = stocks
    closes = [100.0 * (1.0005**i) for i in range(260)]
    await _seed_equity(factory, "ABCD", closes)
    body = (await client.get("/api/stocks/ABCD/forecast")).json()
    assert body["status"] == "ok"
    assert body["last_close"] == pytest.approx(closes[-1])
    assert len(body["dates"]) == len(body["median"]) == 21
    assert body["dates"][0] > body["last_date"]
    assert set(body["bands"]) == {"50", "80", "95"}
    assert body["direction"]["status"] in {"call", "none"}


async def test_live_quote_uses_server_key_and_is_cached(stocks):
    client, _, app = stocks
    bodies = {
        "/v2/stocks/ABCD/snapshot": {
            "latestTrade": {"t": "2026-12-14T15:00:00Z", "p": 110.0},
            "latestQuote": {"bp": 109.9, "ap": 110.1},
            "dailyBar": {"o": 100, "h": 111, "l": 99, "c": 110, "v": 5000},
            "prevDailyBar": {"c": 100.0},
        }
    }

    def handler(request):
        return httpx.Response(200, json=bodies[request.url.path])

    transport, seen = _routes(handler)
    app.state.alpaca_transport = transport
    first = (await client.get("/api/stocks/ABCD/live")).json()
    second = (await client.get("/api/stocks/ABCD/live")).json()
    assert first["price"] == 110.0
    assert first["change"] == pytest.approx(10.0)
    assert first["change_pct"] == pytest.approx(10.0)
    assert first == second
    assert len(seen) == 1
    assert seen[0].headers["APCA-API-KEY-ID"] == "KEY-ID-TEST"
    assert seen[0].url.params["feed"] == "iex"
    assert "SECRET-TEST" not in json.dumps(first)


async def test_live_reports_alpaca_failure_without_secrets(stocks):
    client, _, app = stocks
    transport, _ = _routes(lambda request: httpx.Response(403, text="forbidden"))
    app.state.alpaca_transport = transport
    response = await client.get("/api/stocks/ABCD/live")
    assert response.status_code == 502
    assert "403" in response.json()["detail"]
    assert "SECRET" not in response.text


async def test_live_without_credentials_is_unavailable(stocks):
    client, _, app = stocks
    app.state.settings = app.state.settings.model_copy(
        update={"alpaca_key_id": None, "alpaca_secret_key": None}
    )
    assert (await client.get("/api/stocks/ABCD/live")).status_code == 503


async def test_intraday_keeps_latest_session_and_follows_pages(stocks):
    client, _, app = stocks
    day1 = datetime(2026, 12, 11, 14, 30, tzinfo=UTC)
    day2 = datetime(2026, 12, 14, 14, 30, tzinfo=UTC)

    def bar(stamp, close):
        return {
            "t": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "o": close,
            "h": close,
            "l": close,
            "c": close,
            "v": 100,
        }

    pages = {
        None: {"bars": [bar(day1, 1.0)], "next_page_token": "p2"},
        "p2": {
            "bars": [bar(day2, 2.0), bar(day2 + timedelta(minutes=5), 3.0)],
            "next_page_token": None,
        },
    }

    def handler(request):
        return httpx.Response(200, json=pages[request.url.params.get("page_token")])

    transport, seen = _routes(handler)
    app.state.alpaca_transport = transport
    body = (await client.get("/api/stocks/ABCD/intraday")).json()
    assert body["session_date"] == "2026-12-14"
    assert [b["close"] for b in body["bars"]] == [2.0, 3.0]
    assert len(seen) == 2
    assert all(r.url.params["timeframe"] == "5Min" for r in seen)


async def test_seconds_reports_warming_up_then_forecasts(stocks):
    from datetime import UTC
    from datetime import datetime as dt

    from mia.market.tape import SecondTape

    client, _, app = stocks
    tape = SecondTape("KEY-ID-TEST", "SECRET-TEST", stream=False)
    app.state.tape = tape
    base = dt(2026, 12, 14, 14, 30, 0, tzinfo=UTC)

    def stamp(i: int) -> str:
        return (base + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%SZ")

    empty = (await client.get("/api/stocks/ABCD/seconds")).json()
    assert empty["forecast"]["status"] == "no_trades"

    for i in range(100):
        tape.add_trade("ABCD", 100.0 + 0.01 * (i % 7), 10, stamp(i))
    warm = (await client.get("/api/stocks/ABCD/seconds?horizon=30")).json()
    assert warm["forecast"]["status"] == "warming_up"
    assert len(warm["bars"]) == 100

    for i in range(100, 400):
        tape.add_trade("ABCD", 100.0 + 0.01 * (i % 7) + 0.0001 * i, 10, stamp(i))
    body = (await client.get("/api/stocks/ABCD/seconds?horizon=30")).json()
    fc = body["forecast"]
    assert fc["status"] == "ok"
    assert len(fc["times"]) == len(fc["median"]) == 30
    assert fc["times"][0] == fc["start_time"] + 1
    assert set(fc["bands"]) == {"50", "80", "95"}
    assert fc["direction"]["status"] in {"call", "none"}
    assert body["stream"] == "idle"


async def test_strategy_rules_catalog(stocks):
    client, _, _ = stocks
    body = (await client.get("/api/strategy/rules")).json()
    assert {r["name"] for r in body["rules"]} == {
        "sma_cross",
        "rsi_reversion",
        "donchian_breakout",
    }
    assert body["min_bars"] == 400


async def test_strategy_backtest_reports_holdout(stocks):
    from mia.strategy.backtest import MIN_BARS

    client, factory, _ = stocks
    closes = [100.0 * (1.0004**i) * (1.0 + 0.02 * ((i // 7) % 2)) for i in range(MIN_BARS + 20)]
    await _seed_equity(factory, "ABCD", closes)
    body = (await client.get("/api/strategy/ABCD/backtest", params={"rule": "sma_cross"})).json()
    assert body["symbol"] == "ABCD"
    assert body["source"] == "ALPACA"
    assert body["configs_tried"] == 8
    assert body["out_of_sample"]["strategy"]["days"] > 0
    assert len(body["equity"]["strategy"]) == len(body["equity"]["dates"]) == len(closes)
    assert body["caveats"]


async def test_strategy_backtest_short_history_and_bad_rule(stocks):
    client, factory, _ = stocks
    await _seed_equity(factory, "ABCD", [10.0, 11.0, 12.0])
    short = await client.get("/api/strategy/ABCD/backtest")
    assert short.status_code == 422
    assert (
        await client.get("/api/strategy/ABCD/backtest", params={"rule": "nope"})
    ).status_code == 422
    assert (
        await client.get("/api/strategy/ABCD/backtest", params={"cost_bps": 999})
    ).status_code == 422
