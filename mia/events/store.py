"""The latest known version of each event, shared by the events API and the event studies."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import distinct_on

from mia.db.models import MarketEvent


def latest_events(known_at: datetime) -> Select[tuple[MarketEvent]]:
    """Events whose newest version was known at ``known_at``. A version is never updated in place,
    so the newest version known at a time is the one with the largest ``first_available``."""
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
    return select(MarketEvent).join(latest, MarketEvent.id == latest.c.id)
