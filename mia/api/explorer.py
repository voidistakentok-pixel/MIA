"""Historical market explorer: point-in-time listings, prices, actions, features and membership.

Every read takes ``as_of`` (ISO 8601, default now). Results match the data known at that
instant. When several sources hold the same listing, the caller must name one with ``source``;
otherwise the response is 409 with the candidate sources.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Annotated, Literal

import polars as pl
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from mia.db.session import create_session_factory
from mia.market.adjust import AdjustmentError, adjust_bars
from mia.market.features import REGISTRY, compute_features
from mia.market.queries import (
    ActionConflictError,
    SourceAmbiguousError,
    choose_source,
    coverage,
    get_asset,
    index_members_on,
    index_sources,
    load_actions,
    load_raw_bars,
    price_sources,
    search_listings,
    utc,
)

router = APIRouter(prefix="/api/explorer", tags=["explorer"])

MAX_ROWS = 20_000
PRICE_FIELDS = ("open", "high", "low", "close", "volume")

AsOf = Annotated[
    str | None,
    Query(description="ISO 8601 instant; naive values are UTC. Default: now."),
]
SourceParam = Annotated[str | None, Query(description="Source code, e.g. alpaca or manual_prices")]


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = create_session_factory(request.app.state.engine)
    async with factory() as session:
        yield session


Session = Annotated[AsyncSession, Depends(get_session)]


def as_of_instant(value: str | None) -> datetime:
    if value is None:
        return utc(None)
    try:
        return utc(datetime.fromisoformat(value))
    except ValueError as exc:
        raise HTTPException(422, f"as_of is not an ISO 8601 instant: {value}") from exc


def _check_range(start: date | None, end: date | None) -> None:
    if start and end and start > end:
        raise HTTPException(422, "start is after end")


async def _require_asset(session: AsyncSession, asset_id: uuid.UUID) -> dict:
    asset = await get_asset(session, asset_id)
    if asset is None:
        raise HTTPException(404, "listing not found")
    return asset


async def _bars_for(
    session: AsyncSession,
    asset_id: uuid.UUID,
    as_of,
    source: str | None,
    adjusted: bool,
) -> tuple[str | None, pl.DataFrame]:
    """Full known history from one source, optionally adjusted. Empty when no data exists."""
    chosen = choose_source(await price_sources(session, asset_id, as_of), source)
    if chosen is None:
        return None, pl.DataFrame()
    raw = await load_raw_bars(session, asset_id, as_of, chosen)
    if not adjusted or raw.is_empty():
        return chosen, raw
    actions = await load_actions(session, asset_id, as_of)
    return chosen, adjust_bars(raw, actions, as_of)


def _bounded(frame: pl.DataFrame, start: date | None, end: date | None) -> pl.DataFrame:
    if start:
        frame = frame.filter(pl.col("price_date") >= start)
    if end:
        frame = frame.filter(pl.col("price_date") <= end)
    if frame.height > MAX_ROWS:
        raise HTTPException(
            422, f"{frame.height} rows requested; narrow start/end (max {MAX_ROWS})"
        )
    return frame


@router.get("/listings")
async def listings(
    session: Session,
    symbol: Annotated[str | None, Query(max_length=64)] = None,
    q: Annotated[str | None, Query(max_length=128, description="name or symbol contains")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict:
    if not symbol and not q:
        raise HTTPException(422, "give symbol or q")
    return {"listings": await search_listings(session, symbol=symbol, query=q, limit=limit)}


@router.get("/listings/{asset_id}")
async def listing(asset_id: uuid.UUID, session: Session) -> dict:
    return await _require_asset(session, asset_id)


@router.get("/listings/{asset_id}/sources")
async def listing_sources(asset_id: uuid.UUID, session: Session, as_of: AsOf = None) -> dict:
    when = as_of_instant(as_of)
    await _require_asset(session, asset_id)
    return {"sources": await price_sources(session, asset_id, when)}


@router.get("/listings/{asset_id}/prices")
async def prices(
    asset_id: uuid.UUID,
    session: Session,
    start: date | None = None,
    end: date | None = None,
    adjustment: Literal["raw", "adjusted"] = "adjusted",
    source: SourceParam = None,
    as_of: AsOf = None,
) -> dict:
    _check_range(start, end)
    when = as_of_instant(as_of)
    await _require_asset(session, asset_id)
    try:
        chosen, frame = await _bars_for(session, asset_id, when, source, adjustment == "adjusted")
    except SourceAmbiguousError as exc:
        raise HTTPException(409, {"detail": str(exc), "sources": exc.sources}) from exc
    except ActionConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except AdjustmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    if adjustment == "adjusted" and not frame.is_empty():
        frame = frame.select(
            "price_date",
            *[pl.col(f"adj_{c}").alias(c) for c in PRICE_FIELDS[:-1]],
            pl.col("adj_volume").alias("volume"),
        )
    elif not frame.is_empty():
        frame = frame.select("price_date", *PRICE_FIELDS)
    bars = _bounded(frame, start, end)
    return {
        "asset_id": str(asset_id),
        "source": chosen,
        "adjustment": adjustment,
        "as_of": when.isoformat(),
        "bars": bars.to_dicts(),
    }


@router.get("/listings/{asset_id}/actions")
async def actions(asset_id: uuid.UUID, session: Session, as_of: AsOf = None) -> dict:
    when = as_of_instant(as_of)
    await _require_asset(session, asset_id)
    try:
        frame = await load_actions(session, asset_id, when)
    except ActionConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"as_of": when.isoformat(), "actions": frame.to_dicts()}


@router.get("/listings/{asset_id}/features")
async def features(
    asset_id: uuid.UUID,
    session: Session,
    start: date | None = None,
    end: date | None = None,
    codes: Annotated[str | None, Query(description="comma-separated feature codes")] = None,
    source: SourceParam = None,
    as_of: AsOf = None,
) -> dict:
    _check_range(start, end)
    when = as_of_instant(as_of)
    selected = [c.strip() for c in codes.split(",") if c.strip()] if codes else None
    unknown = [c for c in selected or [] if c not in REGISTRY]
    if unknown:
        raise HTTPException(422, f"unknown feature code(s): {', '.join(unknown)}")
    await _require_asset(session, asset_id)
    try:
        chosen, frame = await _bars_for(session, asset_id, when, source, adjusted=True)
    except SourceAmbiguousError as exc:
        raise HTTPException(409, {"detail": str(exc), "sources": exc.sources}) from exc
    except ActionConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except AdjustmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    rows: list[dict] = []
    if not frame.is_empty():
        # Features use the full known history so a value never depends on the requested start.
        rows = _bounded(compute_features(frame, selected), start, end).to_dicts()
    return {
        "asset_id": str(asset_id),
        "source": chosen,
        "as_of": when.isoformat(),
        "features": [
            {"code": c, "version": REGISTRY[c].version, "key": REGISTRY[c].key}
            for c in (selected or list(REGISTRY))
        ],
        "rows": rows,
    }


@router.get("/features")
async def feature_registry() -> dict:
    return {
        "features": [
            {
                "code": s.code,
                "version": s.version,
                "family": s.family,
                "description": s.description,
                "parameters": s.parameters,
            }
            for s in REGISTRY.values()
        ]
    }


@router.get("/indexes/{asset_id}/members")
async def index_members(
    asset_id: uuid.UUID,
    session: Session,
    on: date | None = None,
    source: SourceParam = None,
    as_of: AsOf = None,
) -> dict:
    when = as_of_instant(as_of)
    day = on or when.date()
    await _require_asset(session, asset_id)
    try:
        chosen = choose_source(await index_sources(session, asset_id, when), source)
    except SourceAmbiguousError as exc:
        raise HTTPException(409, {"detail": str(exc), "sources": exc.sources}) from exc
    members = await index_members_on(session, asset_id, day, when, chosen) if chosen else []
    return {
        "index_asset_id": str(asset_id),
        "source": chosen,
        "on": day.isoformat(),
        "as_of": when.isoformat(),
        "members": members,
    }


@router.get("/coverage")
async def coverage_report(session: Session) -> dict:
    return {"coverage": await coverage(session)}
