from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from mia.api.stocks import _minute_grid
from mia.market.minute import (
    FEED,
    MinuteIngestError,
    completed_window,
    fetch_symbol,
    finished_rows,
)

NOW = datetime(2026, 12, 14, 15, 30, 45, tzinfo=UTC)


def _bar(stamp: datetime, close: float = 10.0, volume: float = 100) -> dict:
    return {
        "t": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "o": close,
        "h": close + 0.5,
        "l": close - 0.5,
        "c": close,
        "v": volume,
        "vw": close,
        "n": 3,
    }


def test_completed_window_ends_before_the_forming_minute() -> None:
    start, end = completed_window(NOW, 2)
    assert end == datetime(2026, 12, 14, 15, 29, 59, tzinfo=UTC)
    assert start == end - timedelta(days=2)


def test_finished_rows_drop_the_forming_minute_and_malformed_bars() -> None:
    asset_id = uuid.uuid4()
    bars = [
        _bar(datetime(2026, 12, 14, 15, 28, tzinfo=UTC)),
        _bar(datetime(2026, 12, 14, 15, 29, tzinfo=UTC)),
        _bar(datetime(2026, 12, 14, 15, 30, tzinfo=UTC)),
        {"t": "2026-12-14T15:27:00Z", "o": 5, "h": 4, "l": 6, "c": 5, "v": 1},
        {"t": "2026-12-14T15:26:00Z", "o": 0, "h": 1, "l": 0, "c": 1},
    ]
    rows, skipped = finished_rows(asset_id, bars, NOW)
    assert [r["bar_time"].minute for r in rows] == [28, 29]
    assert skipped == 3
    assert all(r["asset_id"] == asset_id and r["source_code"] == "ALPACA" for r in rows)


def test_minute_grid_carries_last_trade_within_a_session_only() -> None:
    day1 = [
        (datetime(2026, 12, 14, 14, 30, tzinfo=UTC), 10.0),
        (datetime(2026, 12, 14, 14, 33, tzinfo=UTC), 11.0),
    ]
    day2 = [(datetime(2026, 12, 15, 14, 30, tzinfo=UTC), 12.0)]
    grid, closes = _minute_grid(day1 + day2)
    assert len(grid) == 4 + 1
    assert list(closes) == [10.0, 10.0, 10.0, 11.0, 12.0]
    assert all(int(t) % 60 == 0 for t in grid)


async def test_fetch_symbol_follows_pages_and_requests_raw_iex() -> None:
    pages = {
        None: {"bars": [_bar(datetime(2026, 12, 14, 14, 30, tzinfo=UTC))], "next_page_token": "p2"},
        "p2": {"bars": [_bar(datetime(2026, 12, 14, 14, 31, tzinfo=UTC))], "next_page_token": None},
    }
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=pages[request.url.params.get("page_token")])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        bars = await fetch_symbol(
            client,
            {"APCA-API-KEY-ID": "k"},
            "ABCD",
            NOW - timedelta(days=1),
            NOW,
        )
    assert len(bars) == 2
    assert len(seen) == 2
    first = seen[0].url.params
    assert first["timeframe"] == "1Min"
    assert first["adjustment"] == "raw"
    assert first["feed"] == FEED == "iex"
    assert "page_token" not in first
    assert seen[1].url.params["page_token"] == "p2"


async def test_fetch_symbol_reports_http_errors_without_the_key() -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(429, text="slow down"))
    ) as client:
        with pytest.raises(MinuteIngestError, match="HTTP 429") as info:
            await fetch_symbol(client, {"APCA-API-KEY-ID": "secret"}, "ABCD", NOW, NOW)
    assert "secret" not in str(info.value)
