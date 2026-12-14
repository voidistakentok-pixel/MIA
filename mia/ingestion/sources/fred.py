"""FRED and ALFRED economic data (requires ``MIA_FRED_API_KEY``).

Uses ``output_type=1`` (observations by real-time period). Each row is one value of one observation
date, with the ``realtime_start`` on which that value was published. That date is the vintage, so
the value is known from the following UTC midnight. Rows with the missing-value marker ``.`` are
skipped.

FRED rejects a real-time window that spans more than 2000 vintages, so the history is requested in
windows of at most ``VINTAGE_CHUNK`` consecutive vintage dates. A value already in effect at the
start of a window comes back with that window's start as its ``realtime_start``. The writer treats
such a repeated value as unchanged, so it is not stored twice.
"""

from __future__ import annotations

import json
from datetime import date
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

API_URL = "https://api.stlouisfed.org/fred/series/observations"
VINTAGE_DATES_URL = "https://api.stlouisfed.org/fred/series/vintagedates"
PAGE_LIMIT = 100_000
VINTAGE_PAGE_LIMIT = 10_000
VINTAGE_CHUNK = 1_000  # FRED rejects real-time windows spanning more than 2000 vintages
ALL_VINTAGES_START = "1776-07-04"  # FRED's documented lower bound for real-time queries
ALL_VINTAGES_END = "9999-12-31"
# FRED series id -> (MIA code suffix, name, unit, frequency)
DEFAULT_SERIES: dict[str, tuple[str, str, str, str]] = {
    "DGS2": ("DGS2", "Market yield on U.S. Treasury, 2-year, constant maturity", "percent", "D"),
    "DGS10": ("DGS10", "Market yield on U.S. Treasury, 10-year, constant maturity", "percent", "D"),
    "DFF": ("DFF", "Effective federal funds rate", "percent", "D"),
    "T10YIE": ("T10YIE", "10-year breakeven inflation rate", "percent", "D"),
    "DFII10": (
        "DFII10",
        "Market yield on U.S. Treasury, 10-year TIPS (real yield)",
        "percent",
        "D",
    ),
    "CPIAUCSL": (
        "CPIAUCSL",
        "Consumer price index, all items, seasonally adjusted",
        "index 1982-1984=100",
        "M",
    ),
    "UNRATE": ("UNRATE", "Unemployment rate, seasonally adjusted", "percent", "M"),
}


@registry.register
class Fred(SourceAdapter):
    code: ClassVar[str] = "FRED"
    name: ClassVar[str] = "FRED and ALFRED (St. Louis Fed economic data, with vintages)"
    base_url: ClassVar[str] = "https://api.stlouisfed.org"
    required_settings: ClassVar[tuple[str, ...]] = ("fred_api_key",)
    min_interval_seconds: ClassVar[dict[str, float]] = {"api.stlouisfed.org": 0.5}
    license_notes: ClassVar[str] = (
        "FRED terms of use: attribution required; the API key must be kept private; "
        "some underlying series carry their own third-party restrictions."
    )
    license_status: ClassVar[str] = "public_free_with_terms"
    default_targets: ClassVar[tuple[str, ...]] = tuple(DEFAULT_SERIES)

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        key = self.settings.fred_api_key
        api_key = key.get_secret_value() if key else ""
        payloads: list[FetchedPayload] = []
        for series_id in self.targets_for(options):
            if series_id not in DEFAULT_SERIES:
                raise IngestionError(f"unknown FRED series id: {series_id}")
            for window_start, window_end in await _vintage_windows(http, series_id, api_key):
                offset = 0
                while True:
                    resp = await http.get(
                        API_URL,
                        params={
                            "series_id": series_id,
                            "api_key": api_key,
                            "file_type": "json",
                            "output_type": "1",
                            "realtime_start": window_start,
                            "realtime_end": window_end,
                            "observation_start": options.start.isoformat(),
                            "observation_end": options.end.isoformat(),
                            "limit": str(PAGE_LIMIT),
                            "offset": str(offset),
                            "sort_order": "asc",
                        },
                    )
                    payloads.append(
                        FetchedPayload(
                            url=resp.url,
                            content_type=resp.content_type,
                            body=resp.body,
                            meta={
                                "series_id": series_id,
                                "offset": offset,
                                "window_start": window_start,
                                "window_end": window_end,
                            },
                        )
                    )
                    doc = _load(resp.body, resp.url)
                    count = int(doc.get("count", 0))
                    offset += PAGE_LIMIT
                    if offset >= count:
                        break
        return payloads

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        series: dict[str, SeriesDef] = {}
        observations: list[Observation] = []
        for payload in payloads:
            doc = _load(payload.body, payload.url)
            series_id = str(payload.meta.get("series_id", ""))
            if series_id not in DEFAULT_SERIES:
                raise IngestionError(f"unexpected FRED series in replay metadata: {series_id!r}")
            suffix, name, unit, frequency = DEFAULT_SERIES[series_id]
            code = f"FRED.{suffix}"
            if code not in series:
                series[code] = SeriesDef(
                    code=code,
                    source_code=self.code,
                    source_series_id=series_id,
                    name=name,
                    unit=unit,
                    frequency=frequency,
                    availability_rule="vintage",
                )
            for row in doc.get("observations", []):
                raw = str(row.get("value", "")).strip()
                if raw in ("", "."):
                    result.skip("missing value marker '.'")
                    continue
                try:
                    value = Decimal(raw)
                except InvalidOperation:
                    result.skip("non-numeric value")
                    continue
                obs_date = date.fromisoformat(row["date"])
                vintage = date.fromisoformat(row["realtime_start"])
                observations.append(
                    Observation(
                        series_code=code,
                        obs_date=obs_date,
                        value=value,
                        vintage=vintage,
                        first_available=available_at(
                            obs_date,
                            rule="vintage",
                            vintage=vintage,
                            first_seen=ctx.ingested_at,
                        ),
                    )
                )
        observations.sort(key=lambda o: (o.series_code, o.obs_date, o.vintage or date.min))
        result.series = sorted(series.values(), key=lambda s: s.code)
        result.observations = observations
        return result


async def _vintage_windows(
    http: HttpFetcher, series_id: str, api_key: str
) -> list[tuple[str, str]]:
    """Return ``(realtime_start, realtime_end)`` windows covering every vintage of a series.

    Each window holds at most ``VINTAGE_CHUNK`` consecutive vintage dates. The first window starts
    at FRED's lower bound so the earliest values keep their own vintage.
    """
    vintages: list[str] = []
    offset = 0
    while True:
        resp = await http.get(
            VINTAGE_DATES_URL,
            params={
                "series_id": series_id,
                "api_key": api_key,
                "file_type": "json",
                "limit": str(VINTAGE_PAGE_LIMIT),
                "offset": str(offset),
                "sort_order": "asc",
            },
        )
        doc = _load(resp.body, resp.url)
        vintages.extend(str(v) for v in doc.get("vintage_dates", []))
        offset += VINTAGE_PAGE_LIMIT
        if offset >= int(doc.get("count", 0)):
            break
    unique = sorted(set(vintages))
    if not unique:
        raise IngestionError(f"FRED returned no vintage dates for {series_id}")
    windows: list[tuple[str, str]] = []
    for start in range(0, len(unique), VINTAGE_CHUNK):
        end = unique[min(start + VINTAGE_CHUNK, len(unique)) - 1]
        window_start = ALL_VINTAGES_START if start == 0 else unique[start]
        windows.append((window_start, end))
    return windows


def _load(body: bytes, url: str) -> dict[str, Any]:
    try:
        doc = json.loads(body)
    except json.JSONDecodeError as exc:
        raise IngestionError(f"FRED response is not JSON: {url}") from exc
    if "error_code" in doc or "error_message" in doc:
        # The message never contains the key; the URL in errors is already redacted by HttpFetcher.
        code = doc.get("error_code", "")
        raise IngestionError(f"FRED error {code}: {doc.get('error_message', '')}")
    return doc
