"""Dated market events: the latest known version of each event as of a point in time, and the
version history of one event.

Read-only. Events are written by ``mia ingest``; the API never fetches. ``as_of`` is the time we
knew the event, so a changed date ingested later does not rewrite what was known earlier.
Classification is applied on read from the event type (see ``mia.events.classify``).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mia.api.explorer import get_session
from mia.db.models import Asset, AssetIdentifier, MarketEvent
from mia.events.classify import classify
from mia.events.entities import EntityIndex
from mia.events.graph import build_graph
from mia.events.store import latest_events
from mia.events.study import macro_event_study
from mia.research.data import Mode

router = APIRouter(prefix="/api/events", tags=["events"])

Session = Annotated[AsyncSession, Depends(get_session)]
Limit = Annotated[int, Query(ge=1, le=1000)]
MAX_ROWS = 5_000


def _known_at(as_of: datetime | None) -> datetime:
    known_at = as_of or datetime.now(UTC)
    if known_at.tzinfo is None:
        raise HTTPException(422, "as_of must include a timezone offset")
    return known_at


def _event(r: MarketEvent) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "source_code": r.source_code,
        "external_id": r.external_id,
        "event_type": r.event_type,
        "status": r.status,
        "time_precision": r.time_precision,
        "occurred_at": r.occurred_at.isoformat(),
        "title": r.title,
        "url": r.url,
        "category": r.category,
        "cik": r.cik,
        "asset_id": str(r.asset_id) if r.asset_id else None,
        "attributes": r.attributes,
        "first_available": r.first_available.isoformat(),
        "ingested_at": r.ingested_at.isoformat(),
        "classification": classify(r.event_type),
    }


@router.get("")
async def list_events(
    session: Session,
    from_: Annotated[date | None, Query(alias="from")] = None,
    to: date | None = None,
    event_type: str | None = None,
    source_code: str | None = None,
    status: Annotated[str | None, Query(pattern="^(confirmed|estimated)$")] = None,
    cik: Annotated[str | None, Query(pattern="^[0-9]{10}$")] = None,
    asset_id: uuid.UUID | None = None,
    as_of: datetime | None = None,
    limit: Limit = 200,
) -> list[dict[str, Any]]:
    """Latest version of each event known at ``as_of`` (default: now), by occurrence time."""
    known_at = _known_at(as_of)
    query = latest_events(known_at)
    if from_:
        query = query.where(
            MarketEvent.occurred_at >= datetime.combine(from_, datetime.min.time(), tzinfo=UTC)
        )
    if to:
        query = query.where(
            MarketEvent.occurred_at
            < datetime.combine(to + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
        )
    if event_type:
        query = query.where(MarketEvent.event_type == event_type)
    if source_code:
        query = query.where(MarketEvent.source_code == source_code)
    if status:
        query = query.where(MarketEvent.status == status)
    if cik:
        query = query.where(MarketEvent.cik == cik)
    if asset_id:
        query = query.where(MarketEvent.asset_id == asset_id)
    query = query.order_by(MarketEvent.occurred_at, MarketEvent.external_id).limit(
        min(limit, MAX_ROWS)
    )
    rows = (await session.execute(query)).scalars().all()
    return [_event(r) for r in rows]


@router.get("/history")
async def history(session: Session, source_code: str, external_id: str) -> list[dict[str, Any]]:
    """Every stored version of one event, oldest first. A version is never updated in place."""
    query = (
        select(MarketEvent)
        .where(MarketEvent.source_code == source_code, MarketEvent.external_id == external_id)
        .order_by(MarketEvent.first_available)
        .limit(MAX_ROWS)
    )
    rows = (await session.execute(query)).scalars().all()
    if not rows:
        raise HTTPException(404, "no event with this source and external_id")
    return [_event(r) for r in rows]


@router.get("/upcoming")
async def upcoming(
    session: Session,
    days: Annotated[int, Query(ge=1, le=366)] = 30,
    event_type: str | None = None,
) -> list[dict[str, Any]]:
    """Latest known version of events from now until ``days`` ahead, soonest first."""
    now = datetime.now(UTC)
    query = (
        latest_events(now)
        .where(MarketEvent.occurred_at >= now, MarketEvent.occurred_at < now + timedelta(days=days))
        .order_by(MarketEvent.occurred_at, MarketEvent.external_id)
        .limit(MAX_ROWS)
    )
    if event_type:
        query = query.where(MarketEvent.event_type == event_type)
    rows = (await session.execute(query)).scalars().all()
    return [_event(r) for r in rows]


@router.get("/graph")
async def graph(
    session: Session,
    from_: Annotated[date | None, Query(alias="from")] = None,
    to: date | None = None,
    event_type: str | None = None,
    as_of: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> dict[str, Any]:
    """Events linked to type, category, candidate channels, source and asset."""
    events = await list_events(
        session, from_=from_, to=to, event_type=event_type, as_of=as_of, limit=limit
    )
    return build_graph(events)


@router.get("/resolve")
async def resolve(
    session: Session, q: Annotated[str, Query(min_length=1, max_length=128)]
) -> dict[str, Any]:
    """Resolve a CIK, identifier, ticker or name. Ambiguous or unknown mentions are not guessed."""
    assets = (await session.execute(select(Asset.id, Asset.symbol, Asset.name))).all()
    idents = (
        await session.execute(
            select(AssetIdentifier.asset_id, AssetIdentifier.id_type, AssetIdentifier.id_value)
        )
    ).all()
    res = EntityIndex.build(
        [(a.id, a.symbol, a.name) for a in assets], [(i[0], i[1], i[2]) for i in idents]
    ).resolve(q)
    return {
        "query": res.query,
        "status": res.status,
        "asset_id": str(res.asset_id) if res.asset_id else None,
        "match": res.match,
        "candidates": [
            {
                "asset_id": str(c.asset_id),
                "symbol": c.symbol,
                "name": c.name,
                "match": c.match,
            }
            for c in res.candidates
        ],
    }


@router.get("/study")
async def study(
    session: Session,
    event_type: str,
    codes: Annotated[str, Query(min_length=1, max_length=400, description="comma-separated")],
    horizon_days: Annotated[int, Query(ge=1, le=60)] = 5,
    max_staleness_days: Annotated[int, Query(ge=0, le=30)] = 7,
    mode: Annotated[Mode, Query()] = "point_in_time",
    as_of: datetime | None = None,
    include_estimated: bool = False,
) -> dict[str, Any]:
    """Change in macro series after dated events versus all days. ``point_in_time`` uses only the
    data known at ``as_of``; ``latest_vintage`` is analysis only."""
    known_at = _known_at(as_of)
    series = [c.strip() for c in codes.split(",") if c.strip()]
    try:
        return await macro_event_study(
            session,
            event_type=event_type,
            codes=series,
            known_at=known_at,
            mode=mode,
            horizon_days=horizon_days,
            max_staleness_days=max_staleness_days,
            include_estimated=include_estimated,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
