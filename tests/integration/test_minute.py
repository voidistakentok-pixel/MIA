"""Minute bars: ingestion into PostgreSQL and the /minutes chart endpoint.

Requires MIA_TEST_DATABASE_URL (disposable database). Alpaca is replaced by a mock transport.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pytest
from sqlalchemy import func, select

from mia.db.models import MinuteBar
from mia.market.minute import ingest_minutes
from tests.integration.test_stocks_api import _routes, _seed_equity

# Reuse the ``stocks`` fixture (fresh schema, app, client) from the stocks API tests.
pytest_plugins = ["tests.integration.test_stocks_api"]

pytestmark = pytest.mark.integration

NEW_YORK = ZoneInfo("America/New_York")

NOW = datetime(2026, 12, 14, 15, 30, 45, tzinfo=UTC)


def _json_bar(stamp: datetime, close: float) -> dict:
    return {
        "t": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "o": close,
        "h": close + 0.1,
        "l": close - 0.1,
        "c": close,
        "v": 500,
        "vw": close,
        "n": 4,
    }


async def _count(factory, asset_id) -> int:
    async with factory() as s:
        return await s.scalar(
            select(func.count()).select_from(MinuteBar).where(MinuteBar.asset_id == asset_id)
        )


async def test_ingest_stores_finished_minutes_once(stocks):
    client, factory, app = stocks
    asset_id = await _seed_equity(factory, "ABCD", [10.0])
    bars = [
        _json_bar(datetime(2026, 12, 14, 15, m, tzinfo=UTC), 10.0 + m / 100)
        for m in (27, 28, 29, 30)
    ]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"bars": bars, "next_page_token": None})

    transport, _ = _routes(handler)
    first = await ingest_minutes(
        factory, app.state.settings, ["ABCD"], 1, now=NOW, transport=transport
    )
    assert first.failed == []
    assert first.symbols["ABCD"].stored == 3
    assert first.symbols["ABCD"].skipped == 1  # the minute still forming
    assert seen[0].headers["APCA-API-KEY-ID"] == "KEY-ID-TEST"

    second = await ingest_minutes(
        factory, app.state.settings, ["ABCD"], 1, now=NOW, transport=transport
    )
    assert second.symbols["ABCD"].stored == 0
    assert await _count(factory, asset_id) == 3


async def test_ingest_reports_missing_listing_and_deletes_old_rows(stocks):
    client, factory, app = stocks
    asset_id = await _seed_equity(factory, "ABCD", [10.0])
    old = NOW - timedelta(days=100)
    async with factory() as s:
        s.add(
            MinuteBar(
                asset_id=asset_id,
                bar_time=old,
                source_code="ALPACA",
                open=Decimal("10"),
                high=Decimal("10"),
                low=Decimal("10"),
                close=Decimal("10"),
                volume=Decimal("1"),
                ingested_at=old,
            )
        )
        await s.commit()

    transport, _ = _routes(lambda request: httpx.Response(200, json={"bars": []}))
    summary = await ingest_minutes(
        factory, app.state.settings, ["ABCD", "NOPE"], 1, now=NOW, transport=transport
    )
    assert summary.failed == ["NOPE"]
    assert "no equity listing" in summary.symbols["NOPE"].error
    assert summary.deleted == 1
    assert await _count(factory, asset_id) == 0


def _seed_sessions(factory, asset_id, sessions: int, source: str = "ALPACA") -> list[float]:
    """Seed ``sessions`` days of 390 regular-session minutes from 09:30 New York time."""
    base = (
        (datetime.now(NEW_YORK) - timedelta(days=3))
        .replace(hour=9, minute=30, second=0, microsecond=0)
        .astimezone(UTC)
    )
    closes: list[float] = []
    rows = []
    for i in range(sessions * 390):
        stamp = base + timedelta(days=i // 390, minutes=i % 390)
        close = 100.0 * (1.0 + 0.002 * np.sin(i / 7.0)) + 0.005 * i
        closes.append(close)
        d = Decimal(str(round(close, 4)))
        rows.append(
            MinuteBar(
                asset_id=asset_id,
                bar_time=stamp,
                source_code=source,
                open=d,
                high=d + Decimal("0.1"),
                low=d - Decimal("0.1"),
                close=d,
                volume=Decimal("100"),
                ingested_at=stamp,
            )
        )
    return rows, closes


async def _store_sessions(factory, asset_id, sessions: int, source: str = "ALPACA") -> list[float]:
    rows, closes = _seed_sessions(factory, asset_id, sessions, source)
    async with factory() as s:
        s.add_all(rows)
        await s.commit()
    return closes


async def test_minutes_endpoint_returns_sessions_and_forecast(stocks):
    client, factory, _ = stocks
    asset_id = await _seed_equity(factory, "ABCD", [10.0])
    closes = await _store_sessions(factory, asset_id, 2)
    body = (await client.get("/api/stocks/ABCD/minutes")).json()
    assert body["bar_seconds"] == 60
    assert body["source"] == "ALPACA"
    assert len(body["sessions"]) == 2
    assert len(body["bars"]) == 780
    assert body["bars"][-1]["close"] == pytest.approx(round(closes[-1], 4))
    forecast = body["forecast"]
    assert forecast["status"] == "ok"
    assert forecast["last_close"] == pytest.approx(round(closes[-1], 4))
    assert len(forecast["times"]) == len(forecast["median"]) == 30
    assert forecast["times"][0] == forecast["start_time"] + 60
    assert set(forecast["bands"]) == {"50", "80", "95"}
    assert forecast["minute_volatility"] > 0


async def test_minutes_endpoint_leaves_out_extended_hours(stocks):
    client, factory, _ = stocks
    asset_id = await _seed_equity(factory, "ABCD", [10.0])
    rows, _ = _seed_sessions(factory, asset_id, 1)
    for stamp in (rows[0].bar_time - timedelta(hours=2), rows[-1].bar_time + timedelta(minutes=30)):
        rows.append(
            MinuteBar(
                asset_id=asset_id,
                bar_time=stamp,
                source_code="ALPACA",
                open=Decimal("10"),
                high=Decimal("10"),
                low=Decimal("10"),
                close=Decimal("10"),
                volume=Decimal("1"),
                ingested_at=stamp,
            )
        )
    async with factory() as s:
        s.add_all(rows)
        await s.commit()
    body = (await client.get("/api/stocks/ABCD/minutes")).json()
    assert len(body["bars"]) == 390
    assert body["forecast"]["status"] == "ok"


async def test_minutes_endpoint_limits_shown_sessions(stocks):
    client, factory, _ = stocks
    asset_id = await _seed_equity(factory, "ABCD", [10.0])
    await _store_sessions(factory, asset_id, 2)
    body = (await client.get("/api/stocks/ABCD/minutes", params={"sessions": 1})).json()
    assert len(body["sessions"]) == 1
    assert len(body["bars"]) == 390
    assert body["forecast"]["status"] == "ok"


async def test_minutes_endpoint_reports_warm_up_and_missing_data(stocks):
    client, factory, _ = stocks
    asset_id = await _seed_equity(factory, "ABCD", [10.0])
    assert (await client.get("/api/stocks/ABCD/minutes")).status_code == 404
    rows, _ = _seed_sessions(factory, asset_id, 1)
    async with factory() as s:
        s.add_all(rows[:50])
        await s.commit()
    body = (await client.get("/api/stocks/ABCD/minutes")).json()
    assert body["forecast"]["status"] == "warming_up"
    assert body["forecast"]["minutes"] == 50


async def test_minutes_endpoint_ignores_other_sources_and_bad_input(stocks):
    client, factory, _ = stocks
    asset_id = await _seed_equity(factory, "ABCD", [10.0])
    await _store_sessions(factory, asset_id, 1, source="OTHER")
    assert (await client.get("/api/stocks/ABCD/minutes")).status_code == 404
    assert (await client.get("/api/stocks/ABCD/minutes", params={"horizon": 0})).status_code == 422
    assert (await client.get("/api/stocks/ABCD/minutes", params={"sessions": 9})).status_code == 422
