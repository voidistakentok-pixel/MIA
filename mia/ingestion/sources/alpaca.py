"""Alpaca historical daily bars (requires ``MIA_ALPACA_KEY_ID`` and ``MIA_ALPACA_SECRET_KEY``).

Bars are requested with ``adjustment=raw`` so the stored close is the unadjusted close. Splits and
dividends are not applied, so a corporate action appears as a break in the series rather than a
restatement. Daily bars are timestamped in UTC and mapped to the New York trading date. Each close
is known from the next UTC midnight after that trading date.

Only the IEX feed is requested, which is available on the free tier. Feed choice matters for
volume and coverage, so the feed is recorded in each payload's URL.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from mia.bitemporal import available_at
from mia.ingestion.base import FetchOptions, SourceAdapter, registry
from mia.ingestion.http import HttpFetcher, IngestionError
from mia.ingestion.types import (
    FetchedPayload,
    Observation,
    ParseContext,
    ParseResult,
    PriceBar,
    SeriesDef,
    StoredPayload,
)

BARS_URL = "https://data.alpaca.markets/v2/stocks/bars"
FEED = "iex"
NEW_YORK = ZoneInfo("America/New_York")
PAGE_LIMIT = 10_000
# A daily bar is only final after the regular session closes; earlier it is a partial bar.
SESSION_FINAL_AFTER = time(16, 30)
# Broad index ETFs, the 11 sector SPDRs and a long-Treasury ETF: a documented substitute for the
# 18-symbol universe in K9, whose original list is not recorded in this repository.
DEFAULT_SYMBOLS: tuple[str, ...] = (
    "SPY",
    "QQQ",
    "IWM",
    "DIA",
    "XLK",
    "XLF",
    "XLE",
    "XLV",
    "XLI",
    "XLP",
    "XLY",
    "XLU",
    "XLB",
    "XLRE",
    "XLC",
    "TLT",
    "AAPL",
    "MSFT",
)


@registry.register
class AlpacaDailyBars(SourceAdapter):
    code: ClassVar[str] = "ALPACA"
    name: ClassVar[str] = "Alpaca historical daily stock bars (IEX feed, raw prices)"
    base_url: ClassVar[str] = "https://data.alpaca.markets"
    required_settings: ClassVar[tuple[str, ...]] = ("alpaca_key_id", "alpaca_secret_key")
    min_interval_seconds: ClassVar[dict[str, float]] = {"data.alpaca.markets": 0.4}
    license_notes: ClassVar[str] = (
        "Alpaca market data terms apply; check them before redistributing data. "
        "The IEX feed covers only IEX-venue trades, so its volume and prices are not "
        "consolidated-tape figures."
    )
    license_status: ClassVar[str] = "api_key_required"
    default_targets: ClassVar[tuple[str, ...]] = DEFAULT_SYMBOLS

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        # Credentials are checked by the runner before fetch is called.
        assert self.settings.alpaca_key_id and self.settings.alpaca_secret_key
        headers = {
            "APCA-API-KEY-ID": self.settings.alpaca_key_id.get_secret_value(),
            "APCA-API-SECRET-KEY": self.settings.alpaca_secret_key.get_secret_value(),
        }
        symbols = [s.strip().upper() for s in self.targets_for(options)]
        end = min(options.end, last_completed_session(datetime.now(UTC)))
        payloads: list[FetchedPayload] = []
        for symbol in symbols:
            page_token: str | None = None
            page = 0
            while True:
                params: dict[str, str] = {
                    "symbols": symbol,
                    "timeframe": "1Day",
                    "start": options.start.isoformat(),
                    "end": end.isoformat(),
                    "adjustment": "raw",
                    "feed": FEED,
                    "limit": str(PAGE_LIMIT),
                    "sort": "asc",
                }
                if page_token:
                    params["page_token"] = page_token
                resp = await http.get(BARS_URL, params=params, headers=headers)
                payloads.append(
                    FetchedPayload(
                        url=resp.url,
                        content_type=resp.content_type,
                        body=resp.body,
                        meta={"symbol": symbol, "page": page},
                    )
                )
                doc = _load(resp.body, resp.url)
                page_token = doc.get("next_page_token") or None
                page += 1
                if not page_token:
                    break
        return payloads

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        series: dict[str, SeriesDef] = {}
        observations: list[Observation] = []
        prices: list[PriceBar] = []
        for payload in payloads:
            doc = _load(payload.body, payload.url)
            bars_by_symbol: dict[str, list[dict[str, Any]]] = doc.get("bars") or {}
            for symbol, bars in bars_by_symbol.items():
                code = f"ALPACA.{symbol.upper()}.CLOSE_RAW"
                if code not in series:
                    series[code] = SeriesDef(
                        code=code,
                        source_code=self.code,
                        source_series_id=symbol.upper(),
                        name=f"{symbol.upper()} daily close, raw (unadjusted), IEX feed",
                        unit="USD",
                        frequency="D",
                        availability_rule="next_day",
                    )
                for bar in bars:
                    try:
                        o, h, low, c = (Decimal(str(bar[k])) for k in ("o", "h", "l", "c"))
                    except (KeyError, InvalidOperation, TypeError):
                        result.skip("bar with missing or non-numeric OHLC")
                        continue
                    if not (0 < low <= min(o, c) and max(o, c) <= h):
                        result.skip("bar with inconsistent OHLC")
                        continue
                    volume = _decimal_or_none(bar.get("v"))
                    vwap = _decimal_or_none(bar.get("vw"))
                    trade_count = bar.get("n")
                    obs_date = _trading_date(bar["t"])
                    first_available = available_at(
                        obs_date, rule="next_day", first_seen=ctx.ingested_at
                    )
                    observations.append(
                        Observation(
                            series_code=code,
                            obs_date=obs_date,
                            value=c,
                            first_available=first_available,
                        )
                    )
                    prices.append(
                        PriceBar(
                            symbol=symbol.upper(),
                            price_date=obs_date,
                            open=o,
                            high=h,
                            low=low,
                            close=c,
                            volume=volume,
                            first_available=first_available,
                            vwap=vwap,
                            trade_count=trade_count if isinstance(trade_count, int) else None,
                        )
                    )
        observations.sort(key=lambda o: (o.series_code, o.obs_date))
        prices.sort(key=lambda b: (b.symbol, b.price_date))
        result.series = sorted(series.values(), key=lambda s: s.code)
        result.observations = observations
        result.prices = prices
        return result


def _decimal_or_none(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def last_completed_session(now: datetime) -> date:
    """Latest trading date whose daily bar is final at ``now``."""
    local = now.astimezone(NEW_YORK)
    if local.time() >= SESSION_FINAL_AFTER:
        return local.date()
    return local.date() - timedelta(days=1)


def _trading_date(stamp: str) -> date:
    instant = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    return instant.astimezone(NEW_YORK).date()


def _load(body: bytes, url: str) -> dict[str, Any]:
    try:
        doc = json.loads(body)
    except json.JSONDecodeError as exc:
        raise IngestionError(f"Alpaca response is not JSON: {url}") from exc
    if "message" in doc and "bars" not in doc:
        raise IngestionError(f"Alpaca error: {doc['message']}")
    return doc
