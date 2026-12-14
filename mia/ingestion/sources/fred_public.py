"""FRED public CSV download for market-level series (no API key required).

Uses the ``fredgraph.csv`` endpoint that serves FRED's public charts. It carries no vintage
dates, so publication time is an assumption: each value is treated as known ``lag`` days after its
observation date, where the lag depends on frequency (``ASSUMED_LAG_DAYS``). The writer then
stores the later of that time and the ingest run that first saw the value, so a value is never
treated as known before it was ingested. Revisions appear as new versions when a later run sees a
changed value; the history starts at the first ingest. Use ``FRED`` (keyed, ALFRED vintages) for
true vintage history.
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
# Assumed publication lag after the observation date, by FRED frequency code.
ASSUMED_LAG_DAYS: dict[str, int] = {"D": 1, "W": 7, "M": 60, "Q": 120}
# FRED series id -> (name, unit, frequency). FRED no longer serves the LBMA gold fix
# (GOLDAMGBD228NLBM returns 404), so gold is not included. BAMLH0A0HYM2 is limited by ICE to
# roughly the last three years on FRED.
DEFAULT_SERIES: dict[str, tuple[str, str, str]] = {
    # Markets
    "VIXCLS": ("CBOE Volatility Index: VIX, close", "index points", "D"),
    "DCOILWTICO": ("Crude oil prices: West Texas Intermediate, daily", "USD per barrel", "D"),
    "DTWEXBGS": ("Trade-weighted U.S. dollar index, broad, daily", "index", "D"),
    "BAMLH0A0HYM2": ("ICE BofA US high-yield option-adjusted spread", "percent", "D"),
    "DGS2": ("Market yield on U.S. Treasury securities, 2-year constant maturity", "percent", "D"),
    "DGS10": (
        "Market yield on U.S. Treasury securities, 10-year constant maturity",
        "percent",
        "D",
    ),
    "DFF": ("Federal funds effective rate", "percent", "D"),
    "T10Y2Y": ("10-year minus 2-year Treasury constant maturity spread", "percent", "D"),
    # Output, prices and activity
    "GDP": ("Gross domestic product, current dollars, quarterly SAAR", "billions of USD", "Q"),
    "GDPC1": (
        "Real gross domestic product, chained 2017 dollars, quarterly SAAR",
        "billions of chained 2017 USD",
        "Q",
    ),
    "PCEPI": ("Personal consumption expenditures price index", "index 2017=100", "M"),
    "PCEPILFE": ("PCE price index excluding food and energy", "index 2017=100", "M"),
    "PPIACO": ("Producer price index, all commodities", "index 1982=100", "M"),
    "INDPRO": ("Industrial production index", "index 2017=100", "M"),
    "HOUST": (
        "Housing starts, total new privately owned housing units",
        "thousands of units, SAAR",
        "M",
    ),
    "UMCSENT": ("University of Michigan consumer sentiment", "index 1966Q1=100", "M"),
    "ICSA": ("Initial jobless claims, seasonally adjusted, weekly", "claims", "W"),
    "BOPGSTB": (
        "Trade balance: goods and services, balance of payments basis",
        "millions of USD",
        "M",
    ),
    # Money, credit and the central bank
    "M2SL": ("M2 money stock, seasonally adjusted", "billions of USD", "M"),
    "WALCL": ("Federal Reserve total assets, Wednesday level", "millions of USD", "W"),
    "GFDEBTN": ("Federal debt: total public debt, quarterly", "millions of USD", "Q"),
    "MORTGAGE30US": ("30-year fixed rate mortgage average, weekly", "percent", "W"),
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
                lag_days=ASSUMED_LAG_DAYS[frequency],
                description=(
                    f"Publication time assumed: observation date + {ASSUMED_LAG_DAYS[frequency]} "
                    "days, and no earlier than the first ingest that saw the value (no vintages)."
                ),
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
                            lag_days=ASSUMED_LAG_DAYS[frequency],
                            first_seen=ctx.ingested_at,
                        ),
                    )
                )
        observations.sort(key=lambda o: (o.series_code, o.obs_date))
        result.series = sorted(series.values(), key=lambda s: s.code)
        result.observations = observations
        return result
