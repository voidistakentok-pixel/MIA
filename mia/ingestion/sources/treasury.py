"""U.S. Treasury daily par yield curve rates (no credentials required)."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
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

CSV_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
    "daily-treasury-rates.csv/{year}/all"
)
_TENOR = re.compile(r"\s*([\d.]+)\s*(Mo|Month|Yr|Year)s?\s*", re.IGNORECASE)


def tenor_code(label: str) -> str:
    """'1 Mo' -> '1M', '1.5 Month' -> '1.5M', '30 Yr' -> '30Y'."""
    match = _TENOR.fullmatch(label)
    if match is None:
        raise IngestionError(f"unrecognised Treasury tenor label: {label!r}")
    number, unit = match.groups()
    return number + ("M" if unit.lower().startswith("mo") else "Y")


@registry.register
class TreasuryYieldCurve(SourceAdapter):
    code: ClassVar[str] = "UST"
    name: ClassVar[str] = "U.S. Treasury daily par yield curve rates"
    base_url: ClassVar[str] = "https://home.treasury.gov"
    min_interval_seconds: ClassVar[dict[str, float]] = {"home.treasury.gov": 1.0}
    license_notes: ClassVar[str] = "U.S. Government publication; no licence restriction stated."
    license_status: ClassVar[str] = "public_domain"

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        payloads: list[FetchedPayload] = []
        for year in range(options.start.year, options.end.year + 1):
            resp = await http.get(
                CSV_URL.format(year=year),
                params={
                    "type": "daily_treasury_yield_curve",
                    "field_tdr_date_value": str(year),
                    "page": "",
                    "_format": "csv",
                },
            )
            payloads.append(
                FetchedPayload(
                    url=resp.url,
                    content_type=resp.content_type,
                    body=resp.body,
                    meta={"year": year},
                )
            )
        return payloads

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        series: dict[str, SeriesDef] = {}
        observations: list[Observation] = []
        for payload in payloads:
            reader = csv.reader(io.StringIO(payload.body.decode("utf-8-sig")))
            header = next(reader, None)
            if not header or header[0].strip().lower() != "date":
                raise IngestionError(f"unexpected Treasury CSV header in {payload.url}")
            columns: list[tuple[int, str]] = []
            for idx, label in enumerate(header[1:], start=1):
                code = "UST.YC." + tenor_code(label.strip())
                columns.append((idx, code))
                if code not in series:
                    series[code] = SeriesDef(
                        code=code,
                        source_code=self.code,
                        source_series_id=label.strip(),
                        name=f"U.S. Treasury par yield, {label.strip()}",
                        unit="percent",
                        frequency="D",
                        availability_rule="next_day",
                    )
            for row in reader:
                if not row or not row[0].strip():
                    continue
                obs_date = datetime.strptime(row[0].strip(), "%m/%d/%Y").date()
                for idx, code in columns:
                    raw = row[idx].strip() if idx < len(row) else ""
                    if raw == "":
                        result.skip("blank yield cell")
                        continue
                    try:
                        value = Decimal(raw)
                    except InvalidOperation:
                        result.skip("non-numeric yield cell")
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
        observations.sort(key=_obs_key)
        result.series = sorted(series.values(), key=lambda s: s.code)
        result.observations = observations
        return result


def _obs_key(obs: Observation) -> tuple[str, date]:
    return obs.series_code, obs.obs_date
