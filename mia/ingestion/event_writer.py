"""Bitemporal writer for dated market events.

An event is keyed by ``(source_code, external_id)`` plus ``first_available``, using the same rules
as the market writer: identical values are never written twice, a changed value is a new version,
and two different values for one version key fail the run. Rows are never updated.

The asset link is set only when the event's CIK maps to exactly one known asset. An event with no
known CIK, or with a CIK that maps to several assets, keeps ``asset_id`` NULL.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mia.db.models import AssetIdentifier, MarketEvent
from mia.ingestion.market_writer import Version, _insert_rows, _plan
from mia.ingestion.types import EventRecord, ParseResult
from mia.ingestion.writer import CHUNK_SIZE, WriteStats


def _payload(ev: EventRecord) -> Version:
    return (
        ev.event_type,
        ev.status,
        ev.time_precision,
        ev.occurred_at,
        ev.title,
        ev.url,
        ev.category,
        ev.cik,
        ev.attributes,
    )


async def _asset_by_cik(session: AsyncSession, ciks: set[str]) -> dict[str, uuid.UUID]:
    found: dict[str, set[uuid.UUID]] = defaultdict(set)
    values = sorted(ciks)
    for start in range(0, len(values), CHUNK_SIZE):
        result = await session.execute(
            select(AssetIdentifier.id_value, AssetIdentifier.asset_id).where(
                AssetIdentifier.id_type == "cik",
                AssetIdentifier.id_value.in_(values[start : start + CHUNK_SIZE]),
            )
        )
        for cik, asset_id in result.all():
            found[cik].add(asset_id)
    return {cik: next(iter(ids)) for cik, ids in found.items() if len(ids) == 1}


async def write_events(
    session: AsyncSession,
    parsed: ParseResult,
    *,
    source_code: str,
    run_id: uuid.UUID,
    ingested_at: datetime,
    stats: WriteStats,
) -> None:
    """Write the event part of a parse result into the database."""
    if not parsed.events:
        return
    ext_ids = sorted({ev.external_id for ev in parsed.events})
    state: dict[tuple[Any, ...], dict[datetime, Version]] = {}
    for start in range(0, len(ext_ids), CHUNK_SIZE):
        result = await session.execute(
            select(
                MarketEvent.external_id,
                MarketEvent.first_available,
                MarketEvent.event_type,
                MarketEvent.status,
                MarketEvent.time_precision,
                MarketEvent.occurred_at,
                MarketEvent.title,
                MarketEvent.url,
                MarketEvent.category,
                MarketEvent.cik,
                MarketEvent.attributes,
            ).where(
                MarketEvent.source_code == source_code,
                MarketEvent.external_id.in_(ext_ids[start : start + CHUNK_SIZE]),
            )
        )
        for row in result.all():
            key = (source_code, row[0])
            state.setdefault(key, {})[row[1]] = tuple(row[2:])

    assets = await _asset_by_cik(session, {ev.cik for ev in parsed.events if ev.cik})

    rows: list[dict[str, Any]] = []
    for ev in parsed.events:
        first_available = max(ev.first_available, ingested_at)
        key = (source_code, ev.external_id)
        if _plan(state, key, first_available, _payload(ev), ev.external_id, stats):
            rows.append(
                {
                    "id": uuid.uuid4(),
                    "source_code": source_code,
                    "external_id": ev.external_id,
                    "event_type": ev.event_type,
                    "status": ev.status,
                    "time_precision": ev.time_precision,
                    "occurred_at": ev.occurred_at,
                    "title": ev.title,
                    "url": ev.url,
                    "category": ev.category,
                    "cik": ev.cik,
                    "asset_id": assets.get(ev.cik) if ev.cik else None,
                    "attributes": ev.attributes,
                    "first_available": first_available,
                    "run_id": run_id,
                    "ingested_at": ingested_at,
                }
            )
    await _insert_rows(session, MarketEvent, rows)
