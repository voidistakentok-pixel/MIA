"""U.S. Bureau of Labor Statistics public data API, version 2 (JSON, POST).

Without a registration key the API allows 10 years per request; with one it allows 20. The key
is optional, so this adapter is always available. Values marked ``-`` are missing and are skipped.
BLS publishes no vintage dates, so revisions are recorded as observed by this pipeline.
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

API_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
# BLS series id -> (MIA series code, name, unit)
SERIES: dict[str, tuple[str, str, str]] = {
    "CUUR0000SA0": (
        "BLS.CPI.NSA",
        "CPI-U, all items, not seasonally adjusted",
        "index 1982-84=100",
    ),
    "CUSR0000SA0": ("BLS.CPI.SA", "CPI-U, all items, seasonally adjusted", "index 1982-84=100"),
    "LNS14000000": ("BLS.UNRATE", "Unemployment rate, seasonally adjusted", "percent"),
    "CES0000000001": (
        "BLS.PAYEMS",
        "Total nonfarm payroll employment, seasonally adjusted",
        "thousands of persons",
    ),
}
# Conservative: first monthly releases arrive roughly two to six weeks after month end.
_LAG_DAYS = 45


@registry.register
class BlsApi(SourceAdapter):
    code: ClassVar[str] = "BLS"
    name: ClassVar[str] = "U.S. Bureau of Labor Statistics Public Data API v2"
    base_url: ClassVar[str] = "https://api.bls.gov"
    min_interval_seconds: ClassVar[dict[str, float]] = {"api.bls.gov": 1.0}
    license_notes: ClassVar[str] = "U.S. Government publication; no licence restriction stated."
    license_status: ClassVar[str] = "public_domain"
    default_targets: ClassVar[tuple[str, ...]] = tuple(SERIES)

    def _window_years(self) -> int:
        return 20 if self.settings.bls_api_key else 10

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        series_ids = list(self.targets_for(options))
        unknown = [s for s in series_ids if s not in SERIES]
        if unknown:
            raise IngestionError(f"unknown BLS series id(s): {', '.join(unknown)}")
        payloads: list[FetchedPayload] = []
        window = self._window_years()
        year = options.start.year
        while year <= options.end.year:
            end_year = min(year + window - 1, options.end.year)
            body: dict[str, Any] = {
                "seriesid": series_ids,
                "startyear": str(year),
                "endyear": str(end_year),
            }
            if self.settings.bls_api_key:
                body["registrationkey"] = self.settings.bls_api_key.get_secret_value()
            resp = await http.post_json(API_URL, body)
            payloads.append(
                FetchedPayload(
                    url=resp.url,
                    content_type=resp.content_type,
                    body=resp.body,
                    meta={"startyear": year, "endyear": end_year, "series": series_ids},
                )
            )
            year = end_year + 1
        for payload in payloads:
            _check_status(payload.body)
        return payloads

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        series: dict[str, SeriesDef] = {}
        observations: list[Observation] = []
        for payload in payloads:
            doc = _check_status(payload.body)
            for entry in doc["Results"]["series"]:
                sid = entry["seriesID"]
                if sid not in SERIES:
                    raise IngestionError(f"unexpected BLS series in response: {sid}")
                code, name, unit = SERIES[sid]
                if code not in series:
                    series[code] = SeriesDef(
                        code=code,
                        source_code=self.code,
                        source_series_id=sid,
                        name=name,
                        unit=unit,
                        frequency="M",
                        availability_rule="assumed_lag",
                        lag_days=_LAG_DAYS,
                    )
                for row in entry.get("data", []):
                    period = row.get("period", "")
                    month = period[1:]
                    if not (period.startswith("M") and month.isdigit() and 1 <= int(month) <= 12):
                        result.skip("non-monthly or annual period")
                        continue
                    raw = str(row.get("value", "")).strip()
                    if raw in ("", "-"):
                        result.skip("missing value marker '-'")
                        continue
                    try:
                        value = Decimal(raw)
                    except InvalidOperation:
                        result.skip("non-numeric value")
                        continue
                    obs_date = date(int(row["year"]), int(period[1:]), 1)
                    observations.append(
                        Observation(
                            series_code=code,
                            obs_date=obs_date,
                            value=value,
                            first_available=available_at(
                                obs_date,
                                rule="assumed_lag",
                                lag_days=_LAG_DAYS,
                                first_seen=ctx.ingested_at,
                            ),
                        )
                    )
        observations.sort(key=lambda o: (o.series_code, o.obs_date))
        result.series = sorted(series.values(), key=lambda s: s.code)
        result.observations = observations
        return result


def _check_status(body: bytes) -> dict[str, Any]:
    try:
        doc = json.loads(body)
    except json.JSONDecodeError as exc:
        raise IngestionError("BLS response is not JSON") from exc
    if doc.get("status") != "REQUEST_SUCCEEDED":
        messages = "; ".join(str(m) for m in doc.get("message", [])) or "no message"
        raise IngestionError(f"BLS request failed: {messages}")
    return doc
