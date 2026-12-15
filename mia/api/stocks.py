"""Stock charts: stored daily history, a price forecast, and live quotes from Alpaca.

History and forecasts come only from stored equity bars (adjusted for splits and dividends).
Live quotes and intraday bars are fetched from Alpaca's IEX feed on request and cached for a few
seconds, so a page polling every few seconds does not call Alpaca every time. The Alpaca key
never leaves the server. Equity listings only; other asset classes are not served here.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import polars as pl
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from mia.api.explorer import _bars_for
from mia.db.models import Asset, AssetClass, MarketPrice, MinuteBar
from mia.db.session import create_session_factory
from mia.market.minute import SOURCE_CODE as MINUTE_SOURCE
from mia.market.queries import (
    SourceAmbiguousError,
    choose_source,
    price_sources,
    search_listings,
)
from mia.market.stock_forecast import HORIZON_MAX, MIN_BARS, fit_walk, forecast
from mia.market.tape import BAR_LIMIT, Bar, SecondTape

router = APIRouter(prefix="/api/stocks", tags=["stocks"])

ALPACA_DATA = "https://data.alpaca.markets/v2/stocks"
FEED = "iex"
CACHE_SECONDS = 10.0
TIMEOUT_SECONDS = 10.0
INTRADAY_LOOKBACK = timedelta(days=4)
INTRADAY_LIMIT = 1000
INTRADAY_MAX_PAGES = 5
SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
PRICE_FIELDS = ("open", "high", "low", "close", "volume")
NEW_YORK = ZoneInfo("America/New_York")
MINUTE_LOOKBACK = timedelta(days=30)
MINUTE_FIT_SESSIONS = 2
MINUTE_MAX_SESSIONS = 5

SymbolPath = Annotated[str, Path(max_length=16, description="Ticker, e.g. AAPL")]


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = create_session_factory(request.app.state.engine)
    async with factory() as session:
        yield session


Session = Annotated[AsyncSession, Depends(get_session)]


def _symbol(raw: str) -> str:
    symbol = raw.strip().upper()
    if not SYMBOL_RE.match(symbol):
        raise HTTPException(422, f"not a stock symbol: {raw}")
    return symbol


def _cache(request: Request) -> dict[tuple[str, str], tuple[float, Any]]:
    """Per-app cache, so separate apps (and tests) never share responses."""
    if not hasattr(request.app.state, "stock_cache"):
        request.app.state.stock_cache = {}
    return request.app.state.stock_cache


def _cached(request: Request, kind: str, symbol: str) -> Any | None:
    hit = _cache(request).get((kind, symbol))
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    return None


def _store(request: Request, kind: str, symbol: str, value: Any) -> Any:
    _cache(request)[(kind, symbol)] = (time.monotonic(), value)
    return value


async def _listing(session: AsyncSession, symbol: str) -> dict[str, Any]:
    """The one equity listing for a symbol. Delisted listings are included."""
    rows = await search_listings(session, symbol=symbol, query=None, limit=50)
    equities = [row for row in rows if row["asset_class"] == "equity"]
    if not equities:
        raise HTTPException(404, f"no equity listing for {symbol}")
    if len(equities) > 1:
        raise HTTPException(409, f"{symbol} matches {len(equities)} listings; use the explorer")
    return equities[0]


async def _daily(session: AsyncSession, symbol: str) -> tuple[dict[str, Any], str, pl.DataFrame]:
    """Adjusted daily bars. Alpaca is preferred when several sources hold the listing."""
    listing = await _listing(session, symbol)
    uid = uuid.UUID(listing["asset_id"])
    sources = await price_sources(session, uid, datetime.now(UTC))
    requested = next((src for src in sources if src.upper() == "ALPACA"), None)
    try:
        source = choose_source(sources, requested)
    except SourceAmbiguousError as exc:
        raise HTTPException(409, f"{symbol} has several price sources: {exc.sources}") from exc
    if source is None:
        raise HTTPException(404, f"no stored prices for {symbol}")
    _, frame = await _bars_for(session, uid, datetime.now(UTC), source, adjusted=True)
    if frame.is_empty():
        raise HTTPException(404, f"no stored prices for {symbol}")
    bars = frame.select(
        "price_date",
        *[pl.col(f"adj_{c}").alias(c) for c in PRICE_FIELDS[:-1]],
        pl.col("adj_volume").alias("volume"),
    ).sort("price_date")
    return listing, source, bars


def _alpaca_headers(request: Request) -> dict[str, str]:
    settings = request.app.state.settings
    if not settings.alpaca_key_id or not settings.alpaca_secret_key:
        raise HTTPException(503, "Alpaca credentials are not configured on the server")
    return {
        "APCA-API-KEY-ID": settings.alpaca_key_id.get_secret_value(),
        "APCA-API-SECRET-KEY": settings.alpaca_secret_key.get_secret_value(),
    }


def _http(request: Request) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=getattr(request.app.state, "alpaca_transport", None),
        timeout=TIMEOUT_SECONDS,
    )


async def _alpaca_get(request: Request, path: str, params: dict[str, Any]) -> dict[str, Any]:
    headers = _alpaca_headers(request)
    try:
        async with _http(request) as client:
            response = await client.get(
                f"{ALPACA_DATA}{path}", params={"feed": FEED, **params}, headers=headers
            )
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Alpaca request failed: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise HTTPException(502, f"Alpaca returned HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError as exc:
        raise HTTPException(502, "Alpaca returned a non-JSON body") from exc
    if not isinstance(body, dict):
        raise HTTPException(502, "Alpaca returned an unexpected body")
    return body


@router.get("/symbols")
async def symbols(session: Session) -> dict:
    """Equity listings that have stored daily history, with the span stored."""
    stmt = (
        select(
            Asset.id,
            Asset.symbol,
            Asset.name,
            func.min(MarketPrice.price_date),
            func.max(MarketPrice.price_date),
        )
        .join(MarketPrice, MarketPrice.asset_id == Asset.id)
        .join(AssetClass, Asset.asset_class_id == AssetClass.id)
        .where(AssetClass.code == "equity", MarketPrice.adjustment == "raw")
        .group_by(Asset.id, Asset.symbol, Asset.name)
        .order_by(Asset.symbol)
    )
    rows = (await session.execute(stmt)).all()
    return {
        "symbols": [
            {
                "symbol": symbol,
                "name": name,
                "asset_id": str(asset_id),
                "first_date": first,
                "last_date": last,
            }
            for asset_id, symbol, name, first, last in rows
        ]
    }


@router.get("/{symbol}/history")
async def history(
    symbol: SymbolPath,
    session: Session,
    start: date | None = None,
    end: date | None = None,
) -> dict:
    sym = _symbol(symbol)
    listing, source, bars = await _daily(session, sym)
    if start:
        bars = bars.filter(pl.col("price_date") >= start)
    if end:
        bars = bars.filter(pl.col("price_date") <= end)
    return {
        "symbol": sym,
        "name": listing["name"],
        "source": source,
        "adjustment": "adjusted",
        "bars": bars.to_dicts(),
    }


@router.get("/{symbol}/forecast")
async def price_forecast(
    symbol: SymbolPath,
    session: Session,
    horizon: Annotated[int, Query(ge=1, le=HORIZON_MAX)] = HORIZON_MAX,
) -> dict:
    sym = _symbol(symbol)
    listing, source, bars = await _daily(session, sym)
    try:
        result = forecast(bars["price_date"].to_list(), bars["close"].to_list(), horizon)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {
        "symbol": sym,
        "name": listing["name"],
        "source": source,
        "last_date": str(bars["price_date"][-1]),
        "last_close": float(bars["close"][-1]),
        **result,
    }


@router.get("/{symbol}/live")
async def live(symbol: SymbolPath, request: Request) -> dict:
    sym = _symbol(symbol)
    cached = _cached(request, "live", sym)
    if cached is not None:
        return cached
    snap = await _alpaca_get(request, f"/{sym}/snapshot", {})
    trade = snap.get("latestTrade") or {}
    quote = snap.get("latestQuote") or {}
    day = snap.get("dailyBar") or {}
    prev = snap.get("prevDailyBar") or {}
    price = trade.get("p")
    if price is None:
        raise HTTPException(502, f"Alpaca has no latest trade for {sym}")
    prev_close = prev.get("c")
    change = price - prev_close if prev_close else None
    result = {
        "symbol": sym,
        "price": price,
        "trade_time": trade.get("t"),
        "bid": quote.get("bp"),
        "ask": quote.get("ap"),
        "day": {
            "open": day.get("o"),
            "high": day.get("h"),
            "low": day.get("l"),
            "close": day.get("c"),
            "volume": day.get("v"),
        },
        "prev_close": prev_close,
        "change": change,
        "change_pct": (change / prev_close * 100) if change is not None else None,
        "feed": FEED,
        "fetched_at": datetime.now(UTC).isoformat(),
    }
    return _store(request, "live", sym, result)


@router.get("/{symbol}/intraday")
async def intraday(symbol: SymbolPath, request: Request) -> dict:
    """Five-minute bars for the most recent session in the last few days."""
    sym = _symbol(symbol)
    cached = _cached(request, "intraday", sym)
    if cached is not None:
        return cached
    start = (datetime.now(UTC) - INTRADAY_LOOKBACK).strftime("%Y-%m-%dT%H:%M:%SZ")
    bars: list[dict[str, Any]] = []
    token: str | None = None
    for _ in range(INTRADAY_MAX_PAGES):
        params: dict[str, Any] = {
            "timeframe": "5Min",
            "start": start,
            "limit": INTRADAY_LIMIT,
            "sort": "asc",
        }
        if token:
            params["page_token"] = token
        body = await _alpaca_get(request, f"/{sym}/bars", params)
        bars.extend(body.get("bars") or [])
        token = body.get("next_page_token")
        if not token:
            break
    if not bars:
        raise HTTPException(404, f"no intraday bars for {sym} in the last 4 days")
    session_date = bars[-1]["t"][:10]
    rows = [
        {
            "time": row["t"],
            "open": row["o"],
            "high": row["h"],
            "low": row["l"],
            "close": row["c"],
            "volume": row["v"],
        }
        for row in bars
        if row["t"][:10] == session_date
    ]
    result = {
        "symbol": sym,
        "session_date": session_date,
        "timeframe": "5Min",
        "feed": FEED,
        "bars": rows,
        "fetched_at": datetime.now(UTC).isoformat(),
    }
    return _store(request, "intraday", sym, result)


def _tape(request: Request) -> SecondTape:
    """The per-second stream, started on first use so the API boots without Alpaca keys."""
    tape = getattr(request.app.state, "tape", None)
    if tape is None:
        settings = request.app.state.settings
        if not settings.alpaca_key_id or not settings.alpaca_secret_key:
            raise HTTPException(503, "Alpaca credentials are not configured on the server")
        tape = SecondTape(
            settings.alpaca_key_id.get_secret_value(), settings.alpaca_secret_key.get_secret_value()
        )
        request.app.state.tape = tape
    return tape


def _second_closes(bars: list[Bar]) -> tuple[np.ndarray, np.ndarray]:
    """One close per second over the last BAR_LIMIT seconds; quiet seconds carry the last close."""
    last = bars[-1].time
    first = max(bars[0].time, last - BAR_LIMIT + 1)
    grid = np.arange(first, last + 1)
    known = [b for b in bars if b.time >= first]
    idx = np.array([b.time - first for b in known])
    vals = np.array([b.close for b in known])
    pos = np.searchsorted(idx, np.arange(len(grid)), side="right") - 1
    return grid, vals[pos]


@router.get("/{symbol}/seconds")
async def seconds(
    symbol: SymbolPath,
    request: Request,
    horizon: Annotated[int, Query(ge=1, le=120)] = 60,
) -> dict:
    """Per-second candles from the IEX trade stream, plus a forecast of the next seconds."""
    sym = _symbol(symbol)
    tape = _tape(request)
    try:
        tape.watch(sym)
    except ValueError as exc:
        raise HTTPException(429, str(exc)) from exc
    bars = tape.bars(sym)
    candles = [
        {
            "time": b.time,
            "open": b.open,
            "high": b.high,
            "low": b.low,
            "close": b.close,
            "volume": b.volume,
        }
        for b in bars
    ]
    result: dict[str, Any] = {
        "symbol": sym,
        "feed": FEED,
        "stream": tape.status,
        "last_error": tape.last_error,
        "bar_seconds": 1,
        "bars": candles,
        "forecast": {"status": "no_trades", "horizon": horizon},
        "fetched_at": datetime.now(UTC).isoformat(),
    }
    if not bars:
        return result
    grid, closes = _second_closes(bars)
    if len(closes) < MIN_BARS:
        result["forecast"] = {
            "status": "warming_up",
            "horizon": horizon,
            "seconds": int(len(closes)),
            "seconds_needed": MIN_BARS,
        }
        return result
    key = (sym, int(grid[-1]), horizon)
    if key not in tape.memo:
        if len(tape.memo) > 200:
            tape.memo.clear()
        fit = fit_walk(closes, horizon, unit="second")
        fit.pop("last_close")
        tape.memo[key] = fit
    fit = tape.memo[key]
    result["forecast"] = {
        "status": "ok",
        "horizon": horizon,
        "start_time": int(grid[-1]),
        "times": [int(grid[-1]) + k for k in range(1, horizon + 1)],
        "last_close": float(closes[-1]),
        **fit,
    }
    return result


# Regular US equity session in New York time, as minutes after midnight. Extended-hours bars are
# stored but not shown or fitted: IEX prints are sparse outside 09:30-16:00 and would skew the fit.
REGULAR_OPEN_MIN = 9 * 60 + 30
REGULAR_CLOSE_MIN = 16 * 60


def _regular_session(when: datetime) -> bool:
    local = when.astimezone(NEW_YORK)
    return REGULAR_OPEN_MIN <= local.hour * 60 + local.minute < REGULAR_CLOSE_MIN


def _minute_grid(bars: list[tuple[datetime, float]]) -> tuple[np.ndarray, np.ndarray]:
    """One close per minute within each session; minutes without trades carry the last close.

    Sessions are gridded separately, so the overnight gap is not filled with a flat price.
    """
    times: list[np.ndarray] = []
    closes: list[np.ndarray] = []
    by_day: dict[date, list[tuple[datetime, float]]] = {}
    for when, close in bars:
        by_day.setdefault(when.astimezone(NEW_YORK).date(), []).append((when, close))
    for day in sorted(by_day):
        pts = sorted(by_day[day], key=lambda p: p[0])
        stamps = np.array([int(p[0].timestamp()) for p in pts])
        vals = np.array([p[1] for p in pts], dtype=float)
        grid = np.arange(stamps[0], stamps[-1] + 1, 60)
        pos = np.searchsorted(stamps, grid, side="right") - 1
        times.append(grid)
        closes.append(vals[pos])
    return np.concatenate(times), np.concatenate(closes)


@router.get("/{symbol}/minutes")
async def minutes(
    symbol: SymbolPath,
    session: Session,
    sessions: Annotated[int, Query(ge=1, le=MINUTE_MAX_SESSIONS)] = MINUTE_FIT_SESSIONS,
    horizon: Annotated[int, Query(ge=1, le=120)] = 30,
) -> dict:
    """One-minute bars from the stored IEX history, regular session only, plus a forecast.

    The forecast is fitted to the last two sessions and projects the next `horizon` minutes.
    """
    sym = _symbol(symbol)
    listing = await _listing(session, sym)
    cutoff = datetime.now(UTC) - MINUTE_LOOKBACK
    stmt = (
        select(
            MinuteBar.bar_time,
            MinuteBar.open,
            MinuteBar.high,
            MinuteBar.low,
            MinuteBar.close,
            MinuteBar.volume,
        )
        .where(
            MinuteBar.asset_id == uuid.UUID(listing["asset_id"]),
            MinuteBar.source_code == MINUTE_SOURCE,
            MinuteBar.bar_time >= cutoff,
        )
        .order_by(MinuteBar.bar_time)
    )
    rows = [row for row in (await session.execute(stmt)).all() if _regular_session(row.bar_time)]
    if not rows:
        raise HTTPException(
            404, f"no stored regular-session minute bars for {sym} in the last 30 days"
        )
    by_day: dict[date, list[Any]] = {}
    for row in rows:
        by_day.setdefault(row.bar_time.astimezone(NEW_YORK).date(), []).append(row)
    days = sorted(by_day)
    shown = days[-sessions:]
    candles = [
        {
            "time": int(row.bar_time.timestamp()),
            "open": float(row.open),
            "high": float(row.high),
            "low": float(row.low),
            "close": float(row.close),
            "volume": float(row.volume) if row.volume is not None else None,
        }
        for day in shown
        for row in by_day[day]
    ]
    result: dict[str, Any] = {
        "symbol": sym,
        "name": listing["name"],
        "source": MINUTE_SOURCE,
        "feed": FEED,
        "bar_seconds": 60,
        "sessions": [str(day) for day in shown],
        "stored_to": rows[-1].bar_time.isoformat(),
        "bars": candles,
        "forecast": {"status": "no_bars", "horizon": horizon},
        "fetched_at": datetime.now(UTC).isoformat(),
    }
    fit_rows = [
        (row.bar_time, float(row.close))
        for day in days[-MINUTE_FIT_SESSIONS:]
        for row in by_day[day]
    ]
    grid, closes = _minute_grid(fit_rows)
    if len(closes) < MIN_BARS:
        result["forecast"] = {
            "status": "warming_up",
            "horizon": horizon,
            "minutes": int(len(closes)),
            "minutes_needed": MIN_BARS,
        }
        return result
    fit = fit_walk(closes, horizon, unit="minute")
    fit.pop("last_close")
    minute_volatility = fit.pop("sigma")
    result["forecast"] = {
        "status": "ok",
        "horizon": horizon,
        "start_time": int(grid[-1]),
        "times": [int(grid[-1]) + 60 * k for k in range(1, horizon + 1)],
        "last_close": float(closes[-1]),
        "minute_volatility": minute_volatility,
        **fit,
    }
    return result
