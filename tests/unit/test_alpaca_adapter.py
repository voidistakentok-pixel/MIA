"""Alpaca daily-bar adapter: pagination, raw prices, parsing and errors. No network."""

import asyncio
import json
from datetime import UTC, date, datetime

import pytest
from pydantic import SecretStr

from mia.config import Settings
from mia.ingestion.base import FetchOptions, registry
from mia.ingestion.http import IngestionError, Response
from mia.ingestion.sources import alpaca as alpaca_module
from mia.ingestion.sources.alpaca import AlpacaDailyBars, _load, _trading_date
from mia.ingestion.types import ParseContext, StoredPayload

INGESTED = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        alpaca_key_id=SecretStr("key-id-test"),
        alpaca_secret_key=SecretStr("secret-test"),
    )


def _no_credentials() -> Settings:
    return Settings(_env_file=None, alpaca_key_id=None, alpaca_secret_key=None)


def _bar(stamp="2026-12-11T05:00:00Z", o=100, h=102, low=99, c=101, **extra):
    return {"t": stamp, "o": o, "h": h, "l": low, "c": c, **extra}


class FakeHttp:
    """Serves a list of JSON pages in order and records each request."""

    def __init__(self, pages: list[dict]) -> None:
        self.pages = list(pages)
        self.calls: list[dict] = []

    async def get(self, url, *, params=None, headers=None):
        self.calls.append(
            {"url": url, "params": dict(params or {}), "headers": dict(headers or {})}
        )
        body = self.pages.pop(0)
        return Response(
            url=f"{url}?symbols={(params or {}).get('symbols')}",
            status=200,
            content_type="application/json",
            body=json.dumps(body).encode(),
        )


def _stored(body: dict, url: str = "https://x/bars?symbols=SPY") -> StoredPayload:
    return StoredPayload(
        sha256="0" * 64,
        url=url,
        content_type="application/json",
        body=json.dumps(body).encode(),
        meta={},
    )


def test_adapter_is_registered_and_reports_its_credentials():
    assert registry.get("ALPACA") is AlpacaDailyBars
    adapter = AlpacaDailyBars(_settings())
    assert adapter.availability().available is True
    assert AlpacaDailyBars(_no_credentials()).availability().available is False


def test_fetch_follows_pagination_and_requests_raw_iex_bars():
    http = FakeHttp(
        [
            {"bars": {"SPY": [_bar()]}, "next_page_token": "tok-2"},
            {"bars": {"SPY": [_bar("2026-12-14T05:00:00Z")]}, "next_page_token": None},
        ]
    )
    adapter = AlpacaDailyBars(_settings())
    options = FetchOptions(start=date(2026, 12, 1), end=date(2026, 12, 10), targets=("spy",))

    payloads = asyncio.run(adapter.fetch(http, options))

    assert len(payloads) == 2
    assert [p.meta for p in payloads] == [
        {"symbol": "SPY", "page": 0},
        {"symbol": "SPY", "page": 1},
    ]
    first, second = http.calls
    assert first["url"] == alpaca_module.BARS_URL
    assert first["params"]["symbols"] == "SPY"
    assert first["params"]["adjustment"] == "raw"
    assert first["params"]["feed"] == "iex"
    assert first["params"]["timeframe"] == "1Day"
    assert first["params"]["end"] == "2026-12-10"
    assert "page_token" not in first["params"]
    assert second["params"]["page_token"] == "tok-2"
    assert first["headers"] == {
        "APCA-API-KEY-ID": "key-id-test",
        "APCA-API-SECRET-KEY": "secret-test",
    }


def test_fetch_never_requests_a_session_that_has_not_closed():
    http = FakeHttp([{"bars": {}, "next_page_token": None}])
    adapter = AlpacaDailyBars(_settings())
    options = FetchOptions(start=date(2020, 1, 1), end=date(2999, 1, 1), targets=("SPY",))

    asyncio.run(adapter.fetch(http, options))

    requested_end = date.fromisoformat(http.calls[0]["params"]["end"])
    assert requested_end < date(2999, 1, 1)


def test_fetch_uses_the_default_universe_when_no_targets_are_given():
    http = FakeHttp([{"bars": {}, "next_page_token": None}] * len(alpaca_module.DEFAULT_SYMBOLS))
    adapter = AlpacaDailyBars(_settings())
    options = FetchOptions(start=date(2026, 1, 1), end=date(2026, 1, 2))

    asyncio.run(adapter.fetch(http, options))

    requested = [call["params"]["symbols"] for call in http.calls]
    assert requested == list(alpaca_module.DEFAULT_SYMBOLS)


def test_parse_maps_bars_to_raw_close_series_and_next_day_availability():
    body = {"bars": {"spy": [_bar(c=101.5, v=1000, vw=100.9, n=42)]}}
    adapter = AlpacaDailyBars(_settings())

    result = adapter.parse([_stored(body)], ParseContext(ingested_at=INGESTED))

    assert [s.code for s in result.series] == ["ALPACA.SPY.CLOSE_RAW"]
    series = result.series[0]
    assert (series.frequency, series.unit, series.availability_rule) == ("D", "USD", "next_day")
    [obs] = result.observations
    assert obs.series_code == "ALPACA.SPY.CLOSE_RAW"
    assert obs.obs_date == date(2026, 12, 11)
    assert obs.value == 101.5
    # The close is known from the UTC midnight after the trading date, not before.
    assert obs.first_available == datetime(2026, 12, 12, tzinfo=UTC)
    [bar] = result.prices
    assert (bar.symbol, bar.price_date) == ("SPY", date(2026, 12, 11))
    assert (bar.open, bar.high, bar.low, bar.close) == (100, 102, 99, 101.5)
    assert str(bar.volume) == "1000"
    assert str(bar.vwap) == "100.9"
    assert bar.trade_count == 42


def test_parse_skips_bars_that_are_incomplete_or_internally_inconsistent():
    bars = [
        {"t": "2026-12-11T05:00:00Z", "o": 100, "h": 102, "l": 99},  # missing close
        _bar("2026-12-14T05:00:00Z", o="abc"),  # non-numeric open
        _bar("2026-12-15T05:00:00Z", o=100, h=99, low=98, c=101),  # high below close
        _bar("2026-12-16T05:00:00Z", o=100, h=102, low=0, c=101),  # non-positive low
        _bar("2026-12-17T05:00:00Z"),  # valid
    ]
    adapter = AlpacaDailyBars(_settings())

    result = adapter.parse([_stored({"bars": {"SPY": bars}})], ParseContext(ingested_at=INGESTED))

    assert result.skipped == {
        "bar with missing or non-numeric OHLC": 2,
        "bar with inconsistent OHLC": 2,
    }
    assert [o.obs_date for o in result.observations] == [date(2026, 12, 17)]


def test_parse_leaves_absent_optional_fields_empty_and_sorts_output():
    bars = [
        _bar("2026-12-14T05:00:00Z", v="not-a-number", vw=None, n="many"),
        _bar("2026-12-11T05:00:00Z"),
    ]
    adapter = AlpacaDailyBars(_settings())

    result = adapter.parse([_stored({"bars": {"SPY": bars}})], ParseContext(ingested_at=INGESTED))

    assert [p.price_date for p in result.prices] == [date(2026, 12, 11), date(2026, 12, 14)]
    later = result.prices[1]
    assert later.volume is None
    assert later.vwap is None
    assert later.trade_count is None


def test_parse_handles_several_symbols_in_one_payload():
    body = {"bars": {"SPY": [_bar()], "QQQ": [_bar(c=200, h=201, low=198, o=199)]}}
    adapter = AlpacaDailyBars(_settings())

    result = adapter.parse([_stored(body)], ParseContext(ingested_at=INGESTED))

    assert [s.code for s in result.series] == ["ALPACA.QQQ.CLOSE_RAW", "ALPACA.SPY.CLOSE_RAW"]
    assert {p.symbol for p in result.prices} == {"SPY", "QQQ"}


def test_error_message_from_alpaca_is_raised_not_parsed():
    with pytest.raises(IngestionError, match="forbidden for this subscription"):
        _load(b'{"message": "forbidden for this subscription"}', "https://x")


def test_non_json_response_is_an_ingestion_error():
    with pytest.raises(IngestionError, match="not JSON"):
        _load(b"<html>gateway</html>", "https://x")


def test_trading_date_maps_the_utc_bar_stamp_to_the_new_york_date():
    # 05:00Z is midnight in New York during standard time.
    assert _trading_date("2026-12-11T05:00:00Z") == date(2026, 12, 11)
    # A stamp without a zone is read as UTC.
    assert _trading_date("2026-12-11T05:00:00") == date(2026, 12, 11)
