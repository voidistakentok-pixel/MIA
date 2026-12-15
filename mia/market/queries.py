"""Read-side queries for the historical explorer. Every query takes an ``as_of`` instant.

Only versions with ``first_available <= as_of`` are read, so results match what was known then.
Prices are returned raw; adjustment happens in ``mia.market.adjust``.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

import polars as pl
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from mia.db.models import (
    Asset,
    AssetClass,
    AssetIdentifier,
    CorporateAction,
    Exchange,
    FeatureDefinition,
    IndexMembership,
    MarketPrice,
)
from mia.market.adjust import ACTION_COLUMNS, newest_known
from mia.market.features import REGISTRY


class SourceAmbiguousError(ValueError):
    """More than one source holds data for the request and the caller did not choose one."""

    def __init__(self, sources: Sequence[str]) -> None:
        self.sources = sorted(sources)
        super().__init__("several sources hold this data; pass source=<code>")


class ActionConflictError(ValueError):
    """Two sources disagree about the same corporate action at the same point in time."""


BAR_SCHEMA: dict[str, pl.DataType] = {
    "price_date": pl.Date,
    "source_code": pl.Utf8,
    "first_available": pl.Datetime("us", "UTC"),
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "volume": pl.Float64,
}
ACTION_SCHEMA: dict[str, pl.DataType] = {
    "action_type": pl.Utf8,
    "ex_date": pl.Date,
    "ratio": pl.Float64,
    "cash_amount": pl.Float64,
    "source_code": pl.Utf8,
    "first_available": pl.Datetime("us", "UTC"),
}
MEMBER_SCHEMA: dict[str, pl.DataType] = {
    "member_asset_id": pl.Utf8,
    "member_from": pl.Date,
    "member_to": pl.Date,
    "source_code": pl.Utf8,
    "first_available": pl.Datetime("us", "UTC"),
}


def _f(value: Any) -> float | None:
    return None if value is None else float(value)


def choose_source(sources: Sequence[str], requested: str | None) -> str | None:
    """Return the one source to read. None means no data at all for the request."""
    if requested:
        return requested
    if not sources:
        return None
    if len(sources) > 1:
        raise SourceAmbiguousError(sources)
    return sources[0]


async def search_listings(
    session: AsyncSession, *, symbol: str | None, query: str | None, limit: int
) -> list[dict[str, Any]]:
    """Find listings by exact symbol or by name/symbol substring. Delisted listings included."""
    stmt = (
        select(Asset, AssetClass.code, Exchange.mic)
        .join(AssetClass, Asset.asset_class_id == AssetClass.id)
        .outerjoin(Exchange, Asset.exchange_id == Exchange.id)
        .order_by(Asset.symbol, Asset.listed_on)
        .limit(limit)
    )
    if symbol:
        stmt = stmt.where(func.upper(Asset.symbol) == symbol.upper())
    elif query:
        pattern = f"%{query}%"
        stmt = stmt.where(Asset.symbol.ilike(pattern) | Asset.name.ilike(pattern))
    else:
        return []
    rows = (await session.execute(stmt)).all()
    return [
        {
            "asset_id": str(asset.id),
            "symbol": asset.symbol,
            "name": asset.name,
            "asset_class": asset_class,
            "exchange_mic": mic,
            "currency": asset.currency,
            "status": asset.status,
            "listed_on": asset.listed_on,
            "delisted_on": asset.delisted_on,
        }
        for asset, asset_class, mic in rows
    ]


async def get_asset(session: AsyncSession, asset_id: uuid.UUID) -> dict[str, Any] | None:
    stmt = (
        select(Asset, AssetClass.code, Exchange.mic)
        .join(AssetClass, Asset.asset_class_id == AssetClass.id)
        .outerjoin(Exchange, Asset.exchange_id == Exchange.id)
        .where(Asset.id == asset_id)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return None
    asset, asset_class, mic = row
    ids = (
        await session.execute(
            select(AssetIdentifier.id_type, AssetIdentifier.id_value)
            .where(AssetIdentifier.asset_id == asset_id)
            .order_by(AssetIdentifier.id_type)
        )
    ).all()
    return {
        "asset_id": str(asset.id),
        "symbol": asset.symbol,
        "name": asset.name,
        "asset_class": asset_class,
        "exchange_mic": mic,
        "currency": asset.currency,
        "status": asset.status,
        "listed_on": asset.listed_on,
        "delisted_on": asset.delisted_on,
        "identifiers": {t: v for t, v in ids},
    }


async def price_sources(session: AsyncSession, asset_id: uuid.UUID, as_of: datetime) -> list[str]:
    stmt = (
        select(MarketPrice.source_code)
        .where(
            MarketPrice.asset_id == asset_id,
            MarketPrice.adjustment == "raw",
            MarketPrice.first_available <= as_of,
        )
        .distinct()
    )
    return sorted((await session.execute(stmt)).scalars().all())


async def load_raw_bars(
    session: AsyncSession, asset_id: uuid.UUID, as_of: datetime, source: str
) -> pl.DataFrame:
    """Newest known raw bar per date from one source. Full history; callers filter by date."""
    stmt = (
        select(
            MarketPrice.price_date,
            MarketPrice.source_code,
            MarketPrice.first_available,
            MarketPrice.open,
            MarketPrice.high,
            MarketPrice.low,
            MarketPrice.close,
            MarketPrice.volume,
        )
        .where(
            MarketPrice.asset_id == asset_id,
            MarketPrice.adjustment == "raw",
            MarketPrice.source_code == source,
            MarketPrice.first_available <= as_of,
        )
        .order_by(MarketPrice.price_date, MarketPrice.first_available)
    )
    rows = [
        {
            "price_date": r.price_date,
            "source_code": r.source_code,
            "first_available": r.first_available,
            "open": _f(r.open),
            "high": _f(r.high),
            "low": _f(r.low),
            "close": _f(r.close),
            "volume": _f(r.volume),
        }
        for r in (await session.execute(stmt)).all()
    ]
    frame = pl.DataFrame(rows, schema=BAR_SCHEMA)
    return newest_known(frame, ["price_date"], as_of) if not frame.is_empty() else frame


async def load_actions(session: AsyncSession, asset_id: uuid.UUID, as_of: datetime) -> pl.DataFrame:
    """Corporate actions known at ``as_of``, one per (type, ex-date).

    Raises ActionConflictError if two sources hold different terms for the same event.
    """
    stmt = (
        select(
            CorporateAction.action_type,
            CorporateAction.ex_date,
            CorporateAction.ratio,
            CorporateAction.cash_amount,
            CorporateAction.source_code,
            CorporateAction.first_available,
        )
        .where(CorporateAction.asset_id == asset_id, CorporateAction.first_available <= as_of)
        .order_by(CorporateAction.ex_date)
    )
    rows = [
        {
            "action_type": r.action_type,
            "ex_date": r.ex_date,
            "ratio": _f(r.ratio),
            "cash_amount": _f(r.cash_amount),
            "source_code": r.source_code,
            "first_available": r.first_available,
        }
        for r in (await session.execute(stmt)).all()
    ]
    frame = pl.DataFrame(rows, schema=ACTION_SCHEMA)
    if frame.is_empty():
        return frame
    per_source = newest_known(frame, ["action_type", "ex_date", "source_code"])
    terms = per_source.group_by(["action_type", "ex_date"]).agg(
        pl.col("ratio").n_unique().alias("n_ratio"),
        pl.col("cash_amount").n_unique().alias("n_cash"),
    )
    conflicts = terms.filter((pl.col("n_ratio") > 1) | (pl.col("n_cash") > 1))
    if not conflicts.is_empty():
        first = conflicts.row(0, named=True)
        raise ActionConflictError(
            f"sources disagree on {first['action_type']} effective {first['ex_date']}"
        )
    return per_source.select(list(ACTION_COLUMNS))


async def index_sources(session: AsyncSession, index_id: uuid.UUID, as_of: datetime) -> list[str]:
    stmt = (
        select(IndexMembership.source_code)
        .where(
            IndexMembership.index_asset_id == index_id,
            IndexMembership.first_available <= as_of,
        )
        .distinct()
    )
    return sorted((await session.execute(stmt)).scalars().all())


async def load_memberships(
    session: AsyncSession, index_id: uuid.UUID, as_of: datetime, source: str
) -> pl.DataFrame:
    """Newest known membership version per (member, start date) from one source."""
    stmt = select(
        IndexMembership.member_asset_id,
        IndexMembership.member_from,
        IndexMembership.member_to,
        IndexMembership.source_code,
        IndexMembership.first_available,
    ).where(
        IndexMembership.index_asset_id == index_id,
        IndexMembership.source_code == source,
        IndexMembership.first_available <= as_of,
    )
    rows = [
        {
            "member_asset_id": str(r.member_asset_id),
            "member_from": r.member_from,
            "member_to": r.member_to,
            "source_code": r.source_code,
            "first_available": r.first_available,
        }
        for r in (await session.execute(stmt)).all()
    ]
    frame = pl.DataFrame(rows, schema=MEMBER_SCHEMA)
    if frame.is_empty():
        return frame
    return newest_known(frame, ["member_asset_id", "member_from"])


async def index_members_on(
    session: AsyncSession, index_id: uuid.UUID, on: date, as_of: datetime, source: str
) -> list[dict[str, Any]]:
    frame = await load_memberships(session, index_id, as_of, source)
    if frame.is_empty():
        return []
    active = frame.filter(
        (pl.col("member_from") <= on)
        & (pl.col("member_to").is_null() | (pl.col("member_to") >= on))
    ).sort("member_asset_id")
    members = active.select("member_asset_id", "member_from", "member_to").to_dicts()
    ids = [uuid.UUID(m["member_asset_id"]) for m in members]
    if not ids:
        return []
    symbols = dict(
        (await session.execute(select(Asset.id, Asset.symbol).where(Asset.id.in_(ids)))).all()
    )
    return [
        {
            "asset_id": m["member_asset_id"],
            "symbol": symbols.get(uuid.UUID(m["member_asset_id"])),
            "member_from": m["member_from"],
            "member_to": m["member_to"],
        }
        for m in members
    ]


async def coverage(session: AsyncSession) -> list[dict[str, Any]]:
    """Per source and asset class: listings, bars and the date span stored."""
    stmt = (
        select(
            MarketPrice.source_code,
            AssetClass.code,
            func.count(distinct(MarketPrice.asset_id)),
            func.count(),
            func.min(MarketPrice.price_date),
            func.max(MarketPrice.price_date),
        )
        .join(Asset, MarketPrice.asset_id == Asset.id)
        .join(AssetClass, Asset.asset_class_id == AssetClass.id)
        .where(MarketPrice.adjustment == "raw")
        .group_by(MarketPrice.source_code, AssetClass.code)
        .order_by(MarketPrice.source_code, AssetClass.code)
    )
    rows = (await session.execute(stmt)).all()
    return [
        {
            "source_code": source,
            "asset_class": asset_class,
            "listings": listings,
            "bars": bars,
            "first_date": first,
            "last_date": last,
        }
        for source, asset_class, listings, bars, first, last in rows
    ]


async def sync_feature_definitions(session: AsyncSession) -> int:
    """Record each registry entry in ``feature_definitions``. Existing (code, version) rows stay."""
    existing = set(
        (await session.execute(select(FeatureDefinition.code, FeatureDefinition.version))).all()
    )
    added = 0
    for spec in REGISTRY.values():
        if (spec.code, spec.version) in existing:
            continue
        session.add(
            FeatureDefinition(
                code=spec.code,
                version=spec.version,
                family=spec.family,
                description=spec.description,
                parameters=spec.parameters,
            )
        )
        added += 1
    await session.commit()
    return added


def utc(value: datetime | None) -> datetime:
    """Interpret naive datetimes as UTC; default to now."""
    if value is None:
        return datetime.now(UTC)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


__all__ = [
    "ActionConflictError",
    "SourceAmbiguousError",
    "choose_source",
    "coverage",
    "get_asset",
    "index_members_on",
    "index_sources",
    "load_actions",
    "load_memberships",
    "load_raw_bars",
    "price_sources",
    "search_listings",
    "sync_feature_definitions",
    "utc",
]
