"""One-minute stock bars from Alpaca's IEX feed, kept for the minute chart and forecast.

Each run requests the last few days of 1-minute bars per symbol and stores the minutes that
have finished. A stored minute is never rewritten (the first copy wins), so repeated runs over
the same window are harmless. Rows older than the retention window are deleted after each run
so the database stays inside its free-tier size. Bars are raw (unadjusted), like the stored
daily closes, so a split appears as a break in the series.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mia.config import Settings
from mia.db.models import Asset, AssetClass, MinuteBar

logger = logging.getLogger(__name__)

BARS_URL = "https://data.alpaca.markets/v2/stocks/{symbol}/bars"
FEED = "iex"
SOURCE_CODE = "ALPACA"
PAGE_LIMIT = 10_000
INSERT_CHUNK = 1_000
RETENTION = timedelta(days=90)
MINUTE = timedelta(minutes=1)
TIMEOUT_SECONDS = 30.0


class MinuteIngestError(Exception):
    """One symbol could not be fetched or stored. The other symbols still run."""


@dataclass
class SymbolResult:
    fetched: int = 0
    skipped: int = 0
    stored: int = 0
    error: str | None = None


@dataclass
class MinuteSummary:
    window_start: datetime
    window_end: datetime
    symbols: dict[str, SymbolResult] = field(default_factory=dict)
    deleted: int = 0

    @property
    def failed(self) -> list[str]:
        return [sym for sym, result in self.symbols.items() if result.error]

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_start": self.window_start.isoformat(),
            "window_end": self.window_end.isoformat(),
            "symbols": {
                sym: {
                    "fetched": r.fetched,
                    "stored": r.stored,
                    "skipped": r.skipped,
                    "error": r.error,
                }
                for sym, r in self.symbols.items()
            },
            "failed": self.failed,
            "deleted_past_retention": self.deleted,
        }


def completed_window(now: datetime, days: int) -> tuple[datetime, datetime]:
    """The requested window. Its end is the last whole minute that has already finished.

    Alpaca returns the minute still forming as a partial bar; ending the request one second
    before the current minute keeps every stored bar final.
    """
    end = now.astimezone(UTC).replace(second=0, microsecond=0) - timedelta(seconds=1)
    return end - timedelta(days=days), end


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(asset_id: uuid.UUID, bar: dict[str, Any], ingested_at: datetime) -> dict[str, Any] | None:
    """One storable row, or None when the bar is malformed or breaks the OHLC rules."""
    try:
        bar_time = datetime.fromisoformat(bar["t"])
        o, h, low, c = (Decimal(str(bar[k])) for k in ("o", "h", "l", "c"))
        if not (o > 0 and h > 0 and low > 0 and c > 0):
            return None
        if not (low <= h and low <= o <= h and low <= c <= h):
            return None
        volume = bar.get("v")
        vwap = bar.get("vw")
        trades = bar.get("n")
        return {
            "asset_id": asset_id,
            "bar_time": bar_time,
            "source_code": SOURCE_CODE,
            "open": o,
            "high": h,
            "low": low,
            "close": c,
            "volume": Decimal(str(volume)) if volume is not None else None,
            "vwap": Decimal(str(vwap)) if vwap is not None else None,
            "trade_count": int(trades) if trades is not None else None,
            "ingested_at": ingested_at,
        }
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None


def finished_rows(
    asset_id: uuid.UUID, bars: list[dict[str, Any]], now: datetime
) -> tuple[list[dict[str, Any]], int]:
    """Rows for minutes that finished before ``now``, and the count of bars that were dropped."""
    current = now.astimezone(UTC).replace(second=0, microsecond=0)
    rows: list[dict[str, Any]] = []
    skipped = 0
    for bar in bars:
        row = _row(asset_id, bar, now)
        if row is None or row["bar_time"] + MINUTE > current:
            skipped += 1
            continue
        rows.append(row)
    return rows, skipped


async def fetch_symbol(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    symbol: str,
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    bars: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        params: dict[str, Any] = {
            "timeframe": "1Min",
            "start": _iso(start),
            "end": _iso(end),
            "limit": PAGE_LIMIT,
            "adjustment": "raw",
            "feed": FEED,
            "sort": "asc",
        }
        if token:
            params["page_token"] = token
        try:
            response = await client.get(
                BARS_URL.format(symbol=symbol), params=params, headers=headers
            )
        except httpx.HTTPError as exc:
            raise MinuteIngestError(f"request failed: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise MinuteIngestError(f"Alpaca returned HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            raise MinuteIngestError("Alpaca returned a non-JSON body") from exc
        bars.extend(body.get("bars") or [])
        token = body.get("next_page_token")
        if not token:
            return bars


async def _equity_asset(session: AsyncSession, symbol: str) -> uuid.UUID:
    ids = (
        (
            await session.execute(
                select(Asset.id)
                .join(AssetClass, Asset.asset_class_id == AssetClass.id)
                .where(
                    AssetClass.code == "equity",
                    Asset.symbol == symbol,
                    Asset.delisted_on.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    if not ids:
        raise MinuteIngestError("no equity listing; run the daily ingestion first")
    if len(ids) > 1:
        raise MinuteIngestError(f"{len(ids)} equity listings share this symbol")
    return ids[0]


async def _store(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    stored = 0
    for start in range(0, len(rows), INSERT_CHUNK):
        stmt = (
            pg_insert(MinuteBar)
            .values(rows[start : start + INSERT_CHUNK])
            .on_conflict_do_nothing(index_elements=["asset_id", "bar_time", "source_code"])
            .returning(MinuteBar.bar_time)
        )
        # RETURNING counts the rows actually inserted; rowcount is unreliable on multi-row upserts.
        stored += len((await session.execute(stmt)).all())
    return stored


async def ingest_minutes(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    symbols: list[str],
    days: int,
    *,
    now: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> MinuteSummary:
    if not settings.alpaca_key_id or not settings.alpaca_secret_key:
        raise MinuteIngestError("Alpaca credentials are not configured")
    now = now or datetime.now(UTC)
    start, end = completed_window(now, days)
    headers = {
        "APCA-API-KEY-ID": settings.alpaca_key_id.get_secret_value(),
        "APCA-API-SECRET-KEY": settings.alpaca_secret_key.get_secret_value(),
    }
    summary = MinuteSummary(window_start=start, window_end=end)
    async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT_SECONDS) as client:
        for symbol in symbols:
            result = summary.symbols[symbol] = SymbolResult()
            try:
                bars = await fetch_symbol(client, headers, symbol, start, end)
                async with sessions() as session:
                    asset_id = await _equity_asset(session, symbol)
                    rows, skipped = finished_rows(asset_id, bars, now)
                    result.fetched = len(bars)
                    result.skipped = skipped
                    result.stored = await _store(session, rows)
                    await session.commit()
            except MinuteIngestError as exc:
                result.error = str(exc)
                logger.warning("minute ingestion failed for %s: %s", symbol, exc)
    async with sessions() as session:
        deleted = await session.execute(
            delete(MinuteBar).where(MinuteBar.bar_time < now - RETENTION)
        )
        summary.deleted = deleted.rowcount or 0
        await session.commit()
    return summary
