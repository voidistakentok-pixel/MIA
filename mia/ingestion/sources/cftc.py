"""CFTC Commitments of Traders, Traders in Financial Futures (TFF) annual archives.

Each archive is a zip with one CSV-format text file. Reports are dated on Tuesdays and published
the following Friday; ``assumed_lag`` of 7 days is used so no value is treated as known early.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import datetime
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

ARCHIVE_URL = "https://www.cftc.gov/files/dea/history/fut_fin_txt_{year}.zip"
FIRST_YEAR = 2010  # earlier TFF archives are not published under this URL scheme

# Market code -> name, as published in the file. Only these markets are ingested by default.
DEFAULT_MARKETS: dict[str, str] = {
    "13874A": "E-MINI S&P 500 - CHICAGO MERCANTILE EXCHANGE",
    "099741": "EURO FX - CHICAGO MERCANTILE EXCHANGE",
    "097741": "JAPANESE YEN - CHICAGO MERCANTILE EXCHANGE",
    "043602": "UST 10Y NOTE - CHICAGO BOARD OF TRADE",
    "042601": "UST 2Y NOTE - CHICAGO BOARD OF TRADE",
}
_CATEGORY = {
    "Dealer": "DEALER",
    "Asset_Mgr": "ASSETMGR",
    "Lev_Money": "LEVMONEY",
    "Other_Rept": "OTHERREPT",
    "Tot_Rept": "TOTREPT",
    "NonRept": "NONREPT",
}
_POSITION_COLUMN = re.compile(
    r"^(?P<cat>" + "|".join(_CATEGORY) + r")_Positions_(?P<side>Long|Short|Spread)_All$"
)
_LAG_DAYS = 7


@registry.register
class CftcTff(SourceAdapter):
    code: ClassVar[str] = "CFTC"
    name: ClassVar[str] = "CFTC Traders in Financial Futures (TFF), futures only"
    base_url: ClassVar[str] = "https://www.cftc.gov"
    min_interval_seconds: ClassVar[dict[str, float]] = {"www.cftc.gov": 1.0}
    license_notes: ClassVar[str] = "U.S. Government publication; no licence restriction stated."
    license_status: ClassVar[str] = "public_domain"
    default_targets: ClassVar[tuple[str, ...]] = tuple(DEFAULT_MARKETS)

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        payloads: list[FetchedPayload] = []
        for year in range(max(options.start.year, FIRST_YEAR), options.end.year + 1):
            resp = await http.get(ARCHIVE_URL.format(year=year))
            payloads.append(
                FetchedPayload(
                    url=resp.url,
                    content_type=resp.content_type,
                    body=resp.body,
                    meta={"year": year},
                )
            )
        if not payloads:
            raise IngestionError("no CFTC archive years in the requested range (earliest is 2010)")
        return payloads

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        series: dict[str, SeriesDef] = {}
        observations: list[Observation] = []
        for payload in payloads:
            text = _read_archive(payload.body, payload.url)
            reader = csv.DictReader(io.StringIO(text))
            columns = reader.fieldnames or []
            position_cols = [c for c in columns if _POSITION_COLUMN.match(c)]
            if "Open_Interest_All" not in columns or not position_cols:
                raise IngestionError(f"unexpected CFTC TFF columns in {payload.url}")
            for row in reader:
                market = (row.get("CFTC_Contract_Market_Code") or "").strip()
                if market not in DEFAULT_MARKETS:
                    continue
                raw_date = row["Report_Date_as_YYYY-MM-DD"].strip()
                obs_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
                for column in ["Open_Interest_All", *position_cols]:
                    code = _series_code(market, column)
                    if code not in series:
                        series[code] = SeriesDef(
                            code=code,
                            source_code=self.code,
                            source_series_id=column,
                            name=f"CFTC TFF {DEFAULT_MARKETS[market]}: {column}",
                            unit="contracts",
                            frequency="W",
                            availability_rule="assumed_lag",
                            lag_days=_LAG_DAYS,
                        )
                    raw = (row.get(column) or "").strip()
                    if raw in ("", "."):
                        result.skip("blank position cell")
                        continue
                    try:
                        value = Decimal(raw)
                    except InvalidOperation:
                        result.skip("non-numeric position cell")
                        continue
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


def _series_code(market: str, column: str) -> str:
    if column == "Open_Interest_All":
        return f"CFTC.TFF.{market}.OI"
    match = _POSITION_COLUMN.match(column)
    assert match is not None  # guarded by the caller
    return f"CFTC.TFF.{market}.{_CATEGORY[match['cat']]}_{match['side'].upper()}"


def _read_archive(body: bytes, url: str) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            names = [n for n in archive.namelist() if n.lower().endswith(".txt")]
            if len(names) != 1:
                raise IngestionError(f"expected one .txt in CFTC archive {url}, found {len(names)}")
            return archive.read(names[0]).decode("latin-1")
    except zipfile.BadZipFile as exc:
        raise IngestionError(f"CFTC archive is not a zip file: {url}") from exc
