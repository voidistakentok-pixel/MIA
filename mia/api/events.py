"""Dated market events: the latest known version of each event as of a point in time, and the
version history of one event.

Read-only. Events are written by ``mia ingest``; the API never fetches. ``as_of`` is the time we
knew the event, so a changed date ingested later does not rewrite what was known earlier.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from mia.api.explorer import get_session
from mia.db.models import MarketEvent

router = APIRouter(prefix="/api/events", tags=["events"])

Session = Annotated[AsyncSession, Depends(get_session)]
Limit = Annotated[int, Query(ge=1, le=1000)]
MAX_ROWS = 5_000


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
    known_at = as_of or datetime.now(UTC)
    if known_at.tzinfo is None:
        raise HTTPException(422, "as_of must include a timezone offset")
    latest = (
        select(MarketEvent.id)
        .where(MarketEvent.first_available <= known_at)
        .ext(distinct_on(MarketEvent.source_code, MarketEvent.external_id))
        .order_by(
            MarketEvent.source_code,
            MarketEvent.external_id,
            MarketEvent.first_available.desc(),
        )
        .subquery()
    )
    query = select(MarketEvent).join(latest, MarketEvent.id == latest.c.id)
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
