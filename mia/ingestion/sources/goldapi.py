"""GoldAPI.io daily precious-metal prices (requires ``MIA_GOLDAPI_KEY``).

Only the gold spot price in US dollars (``XAU/USD``) is supported. The history endpoint returns one
price per day for an inclusive range of at most ``MAX_RANGE_DAYS`` days, so the requested period
is split into windows of that size. Dates without data are omitted by GoldAPI and are not invented.

Each daily price is treated as known from the next UTC midnight after its date (``next_day``), the
same conservative rule used for end-of-day prices. The endpoint gives no publication time or
vintage, so no earlier availability is claimed.

The free plan allows 150 requests per calendar month across the whole account. The adapter
therefore requires explicit targets, so the unattended scheduler never runs it. Use
``mia ingest GOLDAPI --targets XAU/USD --start ... --end ...``. A window of up to 90 days costs one
request. Requests for future dates are never sent. A 403 is not retried, so an exhausted quota or
an invalid key stops the run immediately.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from mia.bitemporal import available_at
from mia.ingestion.base import FetchOptions, SourceAdapter, registry
from mia.ingestion.http import HttpFetcher, IngestionError
from mia.ingestion.types import (
    FetchedPayload,
    Observation,
    ParseContext,
    ParseResult,
    SeriesDef,
    StoredPayload,
)

BASE_URL = "https://www.goldapi.io"
HISTORY_PATH = "/api/history/{metal}/{currency}"
MAX_RANGE_DAYS = 90  # GoldAPI rejects inclusive ranges longer than 90 days
# MIA target -> (metal symbol, currency code, MIA code, name, unit)
SUPPORTED: dict[str, tuple[str, str, str, str, str]] = {
    "XAU/USD": (
        "XAU",
        "USD",
        "GOLDAPI.XAU_USD",
        "Gold spot price, daily, in US dollars (GoldAPI.io)",
        "USD per troy ounce",
    ),
}


@registry.register
class GoldApi(SourceAdapter):
    code: ClassVar[str] = "GOLDAPI"
    name: ClassVar[str] = "GoldAPI.io daily precious-metal prices"
    base_url: ClassVar[str] = BASE_URL
    required_settings: ClassVar[tuple[str, ...]] = ("goldapi_key",)
    min_interval_seconds: ClassVar[dict[str, float]] = {"www.goldapi.io": 0.25}
    license_notes: ClassVar[str] = (
        "GoldAPI.io terms of service apply. The terms page could not be read when this adapter "
        "was written, so the licence status is 'unknown' until the operator confirms the terms. "
        "Free-plan quota: 150 shared requests per calendar month."
    )
    license_status: ClassVar[str] = "unknown"
    # Empty defaults and requires_targets keep the unattended scheduler from spending the quota.
    default_targets: ClassVar[tuple[str, ...]] = ()
    requires_targets: ClassVar[bool] = True

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        # Credentials are checked by the runner before fetch is called.
        assert self.settings.goldapi_key
        headers = {"x-access-token": self.settings.goldapi_key.get_secret_value()}
        targets = self.targets_for(options)
        if not targets:
            raise IngestionError("GOLDAPI needs explicit targets, for example --targets XAU/USD")
        # Prices for future dates do not exist and GoldAPI rejects them, so stop at today (UTC).
        end = min(options.end, datetime.now(UTC).date())
        payloads: list[FetchedPayload] = []
        for target in targets:
            if target not in SUPPORTED:
                raise IngestionError(f"unsupported GOLDAPI target: {target!r}")
            metal, currency, _, _, _ = SUPPORTED[target]
            for window_start, window_end in _windows(options.start, end):
                resp = await http.get(
                    BASE_URL + HISTORY_PATH.format(metal=metal, currency=currency),
                    params={"from": window_start.isoformat(), "to": window_end.isoformat()},
                    headers=headers,
                )
                payloads.append(
                    FetchedPayload(
                        url=resp.url,
                        content_type=resp.content_type,
                        body=resp.body,
                        meta={
                            "target": target,
                            "from": window_start.isoformat(),
                            "to": window_end.isoformat(),
                        },
                    )
                )
        return payloads

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        series: dict[str, SeriesDef] = {}
        observations: list[Observation] = []
        for payload in payloads:
            doc = _load(payload.body, payload.url)
            target = str(payload.meta.get("target", ""))
            if target not in SUPPORTED:
                raise IngestionError(f"unexpected GOLDAPI target in replay metadata: {target!r}")
            metal, currency, code, name, unit = SUPPORTED[target]
            if (doc.get("metal"), doc.get("currency")) != (metal, currency):
                raise IngestionError(f"GOLDAPI returned a different pair than requested: {doc}")
            if code not in series:
                series[code] = SeriesDef(
                    code=code,
                    source_code=self.code,
                    source_series_id=target,
                    name=name,
                    unit=unit,
                    frequency="D",
                    availability_rule="next_day",
                )
            for point in doc.get("prices", []):
                try:
                    value = Decimal(str(point["price"]))
                    obs_date = date.fromisoformat(str(point["date"]))
                except (KeyError, InvalidOperation, ValueError, TypeError):
                    result.skip("price point with missing or malformed date or price")
                    continue
                if value <= 0:
                    result.skip("non-positive price")
                    continue
                observations.append(
                    Observation(
                        series_code=code,
                        obs_date=obs_date,
                        value=value,
                        first_available=available_at(
                            obs_date, rule="next_day", first_seen=ctx.ingested_at
                        ),
                    )
                )
        observations.sort(key=lambda o: (o.series_code, o.obs_date))
        result.series = sorted(series.values(), key=lambda s: s.code)
        result.observations = observations
        return result


def _windows(start: date, end: date) -> list[tuple[date, date]]:
    """Split the inclusive range ``start..end`` into windows of at most ``MAX_RANGE_DAYS`` days."""
    windows: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        window_end = min(cursor + timedelta(days=MAX_RANGE_DAYS - 1), end)
        windows.append((cursor, window_end))
        cursor = window_end + timedelta(days=1)
    return windows


def _load(body: bytes, url: str) -> dict[str, Any]:
    try:
        doc = json.loads(body)
    except json.JSONDecodeError as exc:
        raise IngestionError(f"GOLDAPI response is not JSON: {url}") from exc
    if not isinstance(doc, dict):
        raise IngestionError(f"GOLDAPI response has an unexpected shape: {url}")
    if "error" in doc or "statusCode" in doc:
        # The message is provider text only; the key is sent in a header and never appears here.
        raise IngestionError(f"GOLDAPI error: {doc.get('message', doc.get('error', ''))}")
    return doc
