"""GoldAPI.io adapter: windows, quota-safe scheduling, headers, parsing. No network."""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from mia.config import Settings
from mia.ingestion.base import FetchOptions
from mia.ingestion.http import IngestionError, Response
from mia.ingestion.scheduler import schedulable
from mia.ingestion.sources.goldapi import MAX_RANGE_DAYS, GoldApi, _windows
from mia.ingestion.types import ParseContext, StoredPayload

KEY = "test-goldapi-key"
INGESTED = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


class FakeHttp:
    def __init__(self, bodies: list[dict]) -> None:
        self.bodies = list(bodies)
        self.calls: list[tuple[str, dict, dict]] = []

    async def get(self, url, *, params=None, headers=None):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        empty = {"metal": "XAU", "currency": "USD", "prices": []}
        body = self.bodies.pop(0) if self.bodies else empty
        return Response(
            url=url, status=200, content_type="application/json", body=json.dumps(body).encode()
        )


def _adapter(**kwargs) -> GoldApi:
    return GoldApi(Settings(goldapi_key=KEY, **kwargs))


def test_windows_cover_range_in_contiguous_chunks_within_the_cap():
    start, end = date(2025, 1, 1), date(2025, 12, 31)
    windows = _windows(start, end)
    assert windows[0][0] == start and windows[-1][1] == end
    for (_, e), (next_s, _) in zip(windows, windows[1:], strict=False):
        assert next_s == e + timedelta(days=1)
    assert all((e - s).days + 1 <= MAX_RANGE_DAYS for s, e in windows)
    assert sum((e - s).days + 1 for s, e in windows) == (end - start).days + 1


def test_fetch_sends_key_in_header_only_and_never_in_params():
    fetcher = FakeHttp([])
    options = FetchOptions(start=date(2025, 1, 1), end=date(2025, 3, 1), targets=("XAU/USD",))
    asyncio.run(_adapter().fetch(fetcher, options))
    assert fetcher.calls, "no request was made"
    for url, params, headers in fetcher.calls:
        assert url == "https://www.goldapi.io/api/history/XAU/USD"
        assert headers == {"x-access-token": KEY}
        assert KEY not in json.dumps(params) and KEY not in url


def test_fetch_never_requests_future_dates():
    today = datetime.now(UTC).date()
    fetcher = FakeHttp([])
    options = FetchOptions(
        start=today - timedelta(days=3),
        end=today + timedelta(days=30),
        targets=("XAU/USD",),
    )
    asyncio.run(_adapter().fetch(fetcher, options))
    assert fetcher.calls
    for _, params, _ in fetcher.calls:
        assert date.fromisoformat(params["to"]) <= today


def test_fetch_with_only_future_dates_makes_no_request():
    today = datetime.now(UTC).date()
    fetcher = FakeHttp([])
    options = FetchOptions(
        start=today + timedelta(days=1), end=today + timedelta(days=5), targets=("XAU/USD",)
    )
    assert asyncio.run(_adapter().fetch(fetcher, options)) == []
    assert fetcher.calls == []


def test_unattended_scheduler_never_runs_goldapi_without_explicit_targets():
    options = FetchOptions(start=date(2025, 1, 1), end=date(2025, 2, 1))
    assert schedulable(_adapter(), options) is False
    explicit = FetchOptions(start=options.start, end=options.end, targets=("XAU/USD",))
    assert schedulable(_adapter(), explicit) is True


def test_fetch_requires_targets_and_rejects_unknown_targets():
    options = FetchOptions(start=date(2025, 1, 1), end=date(2025, 1, 2))
    with pytest.raises(IngestionError, match="explicit targets"):
        asyncio.run(_adapter().fetch(FakeHttp([]), options))
    bad = FetchOptions(start=date(2025, 1, 1), end=date(2025, 1, 2), targets=("XAG/USD",))
    with pytest.raises(IngestionError, match="unsupported"):
        asyncio.run(_adapter().fetch(FakeHttp([]), bad))


def test_missing_key_marks_adapter_unavailable(monkeypatch):
    monkeypatch.delenv("MIA_GOLDAPI_KEY", raising=False)
    availability = GoldApi(Settings(_env_file=None)).availability()
    assert availability.available is False
    assert "MIA_GOLDAPI_KEY" in availability.reason


def _payload(body: dict, target: str = "XAU/USD") -> StoredPayload:
    return StoredPayload(
        sha256="x",
        url="https://www.goldapi.io/api/history/XAU/USD",
        content_type="application/json",
        body=json.dumps(body).encode(),
        meta={"target": target, "from": "2025-01-01", "to": "2025-01-31"},
    )


def test_parse_stores_daily_prices_with_next_day_availability():
    body = {
        "metal": "XAU",
        "currency": "USD",
        "from": "2025-01-01",
        "to": "2025-01-31",
        "prices": [
            {"date": "2025-01-02", "price": 2658.12},
            {"date": "2025-01-03", "price": 2640.45},
        ],
    }
    ctx = ParseContext(ingested_at=INGESTED)
    result = _adapter().parse([_payload(body)], ctx)
    assert [s.code for s in result.series] == ["GOLDAPI.XAU_USD"]
    assert result.series[0].availability_rule == "next_day"
    assert result.series[0].frequency == "D"
    assert [o.obs_date for o in result.observations] == [date(2025, 1, 2), date(2025, 1, 3)]
    assert result.observations[0].value == Decimal("2658.12")
    # Known from the next UTC midnight, regardless of when the run happened.
    assert result.observations[0].first_available == datetime(2025, 1, 3, tzinfo=UTC)


def test_parse_leaves_missing_dates_missing_and_skips_bad_points():
    body = {
        "metal": "XAU",
        "currency": "USD",
        "from": "2025-01-01",
        "to": "2025-01-05",
        "prices": [
            {"date": "2025-01-02", "price": 2650.0},
            {"date": "2025-01-04", "price": 0},
            {"date": "2025-01-05", "price": "n/a"},
        ],
    }
    result = _adapter().parse([_payload(body)], ParseContext(ingested_at=INGESTED))
    assert [o.obs_date for o in result.observations] == [date(2025, 1, 2)]
    assert sum(result.skipped.values()) == 2


def test_parse_rejects_error_bodies_and_pair_mismatch():
    ctx = ParseContext(ingested_at=INGESTED)
    with pytest.raises(IngestionError, match="Invalid or missing API key"):
        _adapter().parse(
            [_payload({"error": "Unauthorized", "message": "Invalid or missing API key"})], ctx
        )
    with pytest.raises(IngestionError, match="different pair"):
        _adapter().parse([_payload({"metal": "XAG", "currency": "USD", "prices": []})], ctx)


def test_fetch_makes_one_request_per_window():
    fetcher = FakeHttp([])
    options = FetchOptions(start=date(2025, 1, 1), end=date(2025, 12, 31), targets=("XAU/USD",))
    payloads = asyncio.run(_adapter().fetch(fetcher, options))
    assert len(payloads) == len(_windows(options.start, min(options.end, datetime.now(UTC).date())))
    assert len(payloads) == len(fetcher.calls)
