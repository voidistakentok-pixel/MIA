"""FRED public CSV download for market-level series (no API key required).

Uses the ``fredgraph.csv`` endpoint that serves FRED's public charts. It carries no vintage
dates, so publication time is an assumption: each value is treated as known one day after its
observation date (``assumed_lag``, lag 1). That is conservative for daily market series. The
values are the current ones, so ``revision_observed`` is false only for series that FRED does
not revise. Use ``FRED`` (keyed, ALFRED vintages) when vintages matter.
"""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import ClassVar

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

CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
ASSUMED_LAG_DAYS = 1
# FRED series id -> (name, unit, frequency). FRED no longer serves the LBMA gold fix
# (GOLDAMGBD228NLBM returns 404), so gold is not included. BAMLH0A0HYM2 is limited by ICE to
# roughly the last three years on FRED.
DEFAULT_SERIES: dict[str, tuple[str, str, str]] = {
    "VIXCLS": ("CBOE Volatility Index: VIX, close", "index points", "D"),
    "DCOILWTICO": ("Crude oil prices: West Texas Intermediate, daily", "USD per barrel", "D"),
    "DTWEXBGS": ("Trade-weighted U.S. dollar index, broad, daily", "index", "D"),
    "BAMLH0A0HYM2": ("ICE BofA US high-yield option-adjusted spread", "percent", "D"),
}


@registry.register
class FredPublic(SourceAdapter):
    code: ClassVar[str] = "FRED_CSV"
    name: ClassVar[str] = "FRED public CSV (market-level series, no key, assumed publication lag)"
    base_url: ClassVar[str] = "https://fred.stlouisfed.org"
    required_settings: ClassVar[tuple[str, ...]] = ()
    min_interval_seconds: ClassVar[dict[str, float]] = {"fred.stlouisfed.org": 0.5}
    license_notes: ClassVar[str] = (
        "FRED terms of use: attribution required. Some underlying series (e.g. VIX, "
        "ICE BofA spreads) carry third-party licence terms; redistribution is not permitted "
        "through this API without review."
    )
    license_status: ClassVar[str] = "public_free_with_terms"
    default_targets: ClassVar[tuple[str, ...]] = tuple(DEFAULT_SERIES)

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        payloads: list[FetchedPayload] = []
        for series_id in self.targets_for(options):
            if series_id not in DEFAULT_SERIES:
                raise IngestionError(f"unknown FRED public series id: {series_id}")
            resp = await http.get(
                CSV_URL,
                params={
                    "id": series_id,
                    "cosd": options.start.isoformat(),
                    "coed": options.end.isoformat(),
                },
            )
            payloads.append(
                FetchedPayload(
                    url=resp.url,
                    content_type=resp.content_type,
                    body=resp.body,
                    meta={"series_id": series_id},
                )
            )
        return payloads

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        series: dict[str, SeriesDef] = {}
        observations: list[Observation] = []
        for payload in payloads:
            series_id = str(payload.meta.get("series_id", ""))
            if series_id not in DEFAULT_SERIES:
                raise IngestionError(f"unexpected FRED public series: {series_id!r}")
            name, unit, frequency = DEFAULT_SERIES[series_id]
            code = f"FRED.{series_id}"
            series[code] = SeriesDef(
                code=code,
                source_code=self.code,
                source_series_id=series_id,
                name=name,
                unit=unit,
                frequency=frequency,
                availability_rule="assumed_lag",
                lag_days=ASSUMED_LAG_DAYS,
                description="Publication time assumed: observation date + 1 day (no vintages).",
            )
            reader = csv.reader(io.StringIO(payload.body.decode("utf-8-sig")))
            header = next(reader, None)
            if not header or len(header) < 2 or header[0].strip() != "observation_date":
                raise IngestionError(f"unexpected FRED CSV header for {series_id}")
            for row in reader:
                if len(row) < 2:
                    continue
                raw = row[1].strip()
                if raw in ("", "."):
                    result.skip("missing value marker '.'")
                    continue
                try:
                    value = Decimal(raw)
                except InvalidOperation:
                    result.skip("non-numeric value")
                    continue
                obs_date = date.fromisoformat(row[0].strip())
                observations.append(
                    Observation(
                        series_code=code,
                        obs_date=obs_date,
                        value=value,
                        first_available=available_at(
                            obs_date,
                            rule="assumed_lag",
                            lag_days=ASSUMED_LAG_DAYS,
                            first_seen=ctx.ingested_at,
                        ),
                    )
                )
        observations.sort(key=lambda o: (o.series_code, o.obs_date))
        result.series = sorted(series.values(), key=lambda s: s.code)
        result.observations = observations
        return result
