"""Bitemporal writer for market data: assets, identifiers, prices, actions and memberships.

Rules match ``mia/ingestion/writer.py``. A version is keyed by its business key plus
``first_available``. Identical values are never written twice. A changed value from the same
source is stored as a new version and counted as a revision. Two different values for the same
version key are a conflict and fail the run. Rows are never updated.

Symbols are resolved to listings point-in-time: a symbol may have several listings over time (a
ticker reused after a delisting), and a price or action is attached to the listing whose interval
contains its date. A symbol with no listing yet gets a placeholder listing with unknown dates.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from mia.db.models import (
    IDENTIFIER_TYPES,
    Asset,
    AssetClass,
    AssetIdentifier,
    CorporateAction,
    DataSourceRegistry,
    IndexMembership,
    MarketPrice,
)
from mia.ingestion.types import ActionRecord, AssetRecord, MembershipRecord, ParseResult, PriceBar
from mia.ingestion.writer import CHUNK_SIZE, WriteStats

ASSET_CLASS_NAMES = {
    "equity": "Equity",
    "etf": "Exchange-traded fund",
    "index": "Index",
}
PRICE_QUANT = Decimal("0.000001")
VOLUME_QUANT = Decimal("0.0001")
RATIO_QUANT = Decimal("0.00000001")
CASH_QUANT = Decimal("0.000001")

Version = tuple[Any, ...]


def _q(value: Decimal | None, quant: Decimal) -> Decimal | None:
    return None if value is None else value.quantize(quant)


def _plan(
    state: dict[tuple[Any, ...], dict[datetime, Version]],
    key: tuple[Any, ...],
    first_available: datetime,
    payload: Version,
    label: str,
    stats: WriteStats,
) -> bool:
    """Record one incoming version. Returns True when a new row must be inserted."""
    versions = state.setdefault(key, {})
    if first_available in versions:
        if versions[first_available] == payload:
            stats.unchanged += 1
        else:
            stats.conflict(f"{label} available {first_available.isoformat()}: values differ")
        return False
    known = max((fa for fa in versions if fa <= first_available), default=None)
    if known is not None and versions[known] == payload:
        stats.unchanged += 1
        return False
    if known is not None:
        stats.revisions += 1
    stats.inserted += 1
    versions[first_available] = payload
    return True


@dataclass
class _Listing:
    id: uuid.UUID
    asset_class: str
    listed_on: date | None
    delisted_on: date | None

    def covers(self, on: date) -> bool:
        return (self.listed_on is None or self.listed_on <= on) and (
            self.delisted_on is None or on <= self.delisted_on
        )


class _Assets:
    def __init__(self, session: AsyncSession, class_ids: dict[str, uuid.UUID]) -> None:
        self.session = session
        self.class_ids = class_ids
        self.by_symbol: dict[str, list[_Listing]] = defaultdict(list)

    async def preload(self, symbols: set[str]) -> None:
        todo = sorted(symbols)
        for start in range(0, len(todo), CHUNK_SIZE):
            chunk = todo[start : start + CHUNK_SIZE]
            rows = await self.session.execute(
                select(
                    Asset.id,
                    Asset.symbol,
                    AssetClass.code,
                    Asset.listed_on,
                    Asset.delisted_on,
                )
                .join(AssetClass, Asset.asset_class_id == AssetClass.id)
                .where(Asset.symbol.in_(chunk))
            )
            for aid, symbol, asset_class, listed_on, delisted_on in rows.all():
                self.by_symbol[symbol].append(_Listing(aid, asset_class, listed_on, delisted_on))

    async def upsert(self, rec: AssetRecord) -> uuid.UUID:
        """Create or update the listing described by ``rec`` and return its id."""
        candidates = self.by_symbol.get(rec.symbol, [])
        exact = [c for c in candidates if c.listed_on == rec.listed_on]
        # A placeholder created by a price or action row for this symbol takes the real dates.
        adopt = (
            rec.listed_on is not None
            and not exact
            and len(candidates) == 1
            and candidates[0].listed_on is None
        )
        target = exact[0] if exact else (candidates[0] if adopt else None)
        if target is None:
            asset = Asset(
                id=uuid.uuid4(),
                symbol=rec.symbol,
                asset_class_id=self.class_ids[rec.asset_class],
                name=rec.name,
                currency=rec.currency,
                status=rec.status,
                listed_on=rec.listed_on,
                delisted_on=rec.delisted_on,
            )
            self.session.add(asset)
            await self.session.flush()
            self.by_symbol[rec.symbol].append(
                _Listing(asset.id, rec.asset_class, rec.listed_on, rec.delisted_on)
            )
            return asset.id
        columns: dict[str, Any] = {
            "asset_class_id": self.class_ids[rec.asset_class],
            "name": rec.name,
            "currency": rec.currency,
            "status": rec.status,
            "delisted_on": rec.delisted_on,
        }
        if adopt:
            columns["listed_on"] = rec.listed_on
            target.listed_on = rec.listed_on
        await self.session.execute(update(Asset).where(Asset.id == target.id).values(**columns))
        target.asset_class = rec.asset_class
        target.delisted_on = rec.delisted_on
        return target.id

    async def resolve(self, symbol: str, on: date, default_class: str) -> uuid.UUID:
        candidates = self.by_symbol.get(symbol, [])
        if not candidates:
            asset = Asset(
                id=uuid.uuid4(),
                symbol=symbol,
                asset_class_id=self.class_ids[default_class],
                name=symbol,
                status="unknown",
            )
            self.session.add(asset)
            await self.session.flush()
            self.by_symbol[symbol].append(_Listing(asset.id, default_class, None, None))
            return asset.id
        covering = [c for c in candidates if c.covers(on)]
        if len(covering) == 1:
            return covering[0].id
        if not covering:
            raise ValueError(f"{symbol} has no listing covering {on.isoformat()}")
        raise ValueError(f"{symbol} has {len(covering)} listings covering {on.isoformat()}")

    async def add_identifiers(
        self, asset_id: uuid.UUID, identifiers: dict[str, str], source_id: uuid.UUID
    ) -> list[dict[str, Any]]:
        return [
            {
                "id": uuid.uuid4(),
                "asset_id": asset_id,
                "id_type": id_type,
                "id_value": id_value,
                "valid_from": None,
                "valid_to": None,
                "source_id": source_id,
            }
            for id_type, id_value in identifiers.items()
            if id_type in IDENTIFIER_TYPES
        ]


async def _class_ids(session: AsyncSession) -> dict[str, uuid.UUID]:
    rows = [
        {"id": uuid.uuid4(), "code": code, "name": name} for code, name in ASSET_CLASS_NAMES.items()
    ]
    await session.execute(
        pg_insert(AssetClass).values(rows).on_conflict_do_nothing(index_elements=["code"])
    )
    result = await session.execute(
        select(AssetClass.code, AssetClass.id).where(AssetClass.code.in_(ASSET_CLASS_NAMES))
    )
    return {code: cid for code, cid in result.all()}


# PostgreSQL allows at most 65535 bind parameters per statement. Each row binds one parameter
# per column, so the chunk is sized by row width, not by row count alone.
MAX_BIND_PARAMETERS = 60_000


async def _insert_rows(session: AsyncSession, model: Any, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    width = max(len(row) for row in rows)
    chunk = max(1, min(CHUNK_SIZE, MAX_BIND_PARAMETERS // width))
    for start in range(0, len(rows), chunk):
        await session.execute(
            pg_insert(model).values(rows[start : start + chunk]).on_conflict_do_nothing()
        )


async def write_market(
    session: AsyncSession,
    parsed: ParseResult,
    *,
    source_code: str,
    run_id: uuid.UUID,
    ingested_at: datetime,
    stats: WriteStats,
) -> None:
    """Write the market-data parts of a parse result into the database."""
    if not (parsed.assets or parsed.prices or parsed.actions or parsed.memberships):
        return
    source_id = (
        await session.execute(
            select(DataSourceRegistry.id).where(DataSourceRegistry.code == source_code)
        )
    ).scalar_one()
    class_ids = await _class_ids(session)
    assets = _Assets(session, class_ids)

    symbols = {a.symbol for a in parsed.assets}
    symbols |= {b.symbol for b in parsed.prices}
    symbols |= {a.symbol for a in parsed.actions}
    symbols |= {m.index_symbol for m in parsed.memberships}
    symbols |= {m.member_symbol for m in parsed.memberships}
    await assets.preload(symbols)

    identifier_rows: list[dict[str, Any]] = []
    for rec in parsed.assets:
        asset_id = await assets.upsert(rec)
        identifier_rows.extend(await assets.add_identifiers(asset_id, rec.identifiers, source_id))
    await _insert_rows(session, AssetIdentifier, identifier_rows)

    await _write_prices(session, parsed.prices, assets, source_code, run_id, ingested_at, stats)
    await _write_actions(session, parsed.actions, assets, source_code, run_id, ingested_at, stats)
    await _write_memberships(
        session, parsed.memberships, assets, source_code, run_id, ingested_at, stats
    )


async def _write_prices(
    session: AsyncSession,
    bars: list[PriceBar],
    assets: _Assets,
    source_code: str,
    run_id: uuid.UUID,
    ingested_at: datetime,
    stats: WriteStats,
) -> None:
    if not bars:
        return
    resolved: list[tuple[uuid.UUID, PriceBar]] = []
    for bar in bars:
        aid = await assets.resolve(bar.symbol, bar.price_date, "equity")
        resolved.append((aid, bar))
    ids = list({aid for aid, _ in resolved})
    lo = min(b.price_date for b in bars)
    hi = max(b.price_date for b in bars)
    adjustments = {b.adjustment for b in bars}

    state: dict[tuple[Any, ...], dict[datetime, Version]] = {}
    for start in range(0, len(ids), CHUNK_SIZE):
        result = await session.execute(
            select(
                MarketPrice.asset_id,
                MarketPrice.price_date,
                MarketPrice.adjustment,
                MarketPrice.first_available,
                MarketPrice.open,
                MarketPrice.high,
                MarketPrice.low,
                MarketPrice.close,
                MarketPrice.volume,
                MarketPrice.vwap,
                MarketPrice.trade_count,
            ).where(
                MarketPrice.asset_id.in_(ids[start : start + CHUNK_SIZE]),
                MarketPrice.price_date >= lo,
                MarketPrice.price_date <= hi,
                MarketPrice.adjustment.in_(adjustments),
                MarketPrice.source_code == source_code,
            )
        )
        for row in result.all():
            key = (row[0], row[1], row[2])
            state.setdefault(key, {})[row[3]] = tuple(row[4:])

    rows: list[dict[str, Any]] = []
    for aid, bar in resolved:
        first_available = max(bar.first_available, ingested_at)
        payload: Version = (
            _q(bar.open, PRICE_QUANT),
            _q(bar.high, PRICE_QUANT),
            _q(bar.low, PRICE_QUANT),
            _q(bar.close, PRICE_QUANT),
            _q(bar.volume, VOLUME_QUANT),
            _q(bar.vwap, PRICE_QUANT),
            bar.trade_count,
        )
        key = (aid, bar.price_date, bar.adjustment)
        label = f"{bar.symbol} {bar.price_date.isoformat()} {bar.adjustment} prices"
        if _plan(state, key, first_available, payload, label, stats):
            rows.append(
                {
                    "id": uuid.uuid4(),
                    "asset_id": aid,
                    "price_date": bar.price_date,
                    "adjustment": bar.adjustment,
                    "open": payload[0],
                    "high": payload[1],
                    "low": payload[2],
                    "close": payload[3],
                    "volume": payload[4],
                    "vwap": payload[5],
                    "trade_count": payload[6],
                    "source_code": source_code,
                    "first_available": first_available,
                    "run_id": run_id,
                    "ingested_at": ingested_at,
                }
            )
    await _insert_rows(session, MarketPrice, rows)


async def _write_actions(
    session: AsyncSession,
    actions: list[ActionRecord],
    assets: _Assets,
    source_code: str,
    run_id: uuid.UUID,
    ingested_at: datetime,
    stats: WriteStats,
) -> None:
    if not actions:
        return
    resolved: list[tuple[uuid.UUID, ActionRecord]] = []
    for act in actions:
        aid = await assets.resolve(act.symbol, act.ex_date, "equity")
        resolved.append((aid, act))
    ids = list({aid for aid, _ in resolved})
    state: dict[tuple[Any, ...], dict[datetime, Version]] = {}
    for start in range(0, len(ids), CHUNK_SIZE):
        result = await session.execute(
            select(
                CorporateAction.asset_id,
                CorporateAction.action_type,
                CorporateAction.ex_date,
                CorporateAction.first_available,
                CorporateAction.record_date,
                CorporateAction.pay_date,
                CorporateAction.ratio,
                CorporateAction.cash_amount,
                CorporateAction.currency,
            ).where(
                CorporateAction.asset_id.in_(ids[start : start + CHUNK_SIZE]),
                CorporateAction.source_code == source_code,
            )
        )
        for row in result.all():
            key = (row[0], row[1], row[2])
            state.setdefault(key, {})[row[3]] = tuple(row[4:])

    rows: list[dict[str, Any]] = []
    for aid, act in resolved:
        first_available = max(act.first_available, ingested_at)
        payload: Version = (
            act.record_date,
            act.pay_date,
            _q(act.ratio, RATIO_QUANT),
            _q(act.cash_amount, CASH_QUANT),
            act.currency,
        )
        key = (aid, act.action_type, act.ex_date)
        label = f"{act.symbol} {act.action_type} ex {act.ex_date.isoformat()}"
        if _plan(state, key, first_available, payload, label, stats):
            rows.append(
                {
                    "id": uuid.uuid4(),
                    "asset_id": aid,
                    "action_type": act.action_type,
                    "ex_date": act.ex_date,
                    "record_date": act.record_date,
                    "pay_date": act.pay_date,
                    "ratio": payload[2],
                    "cash_amount": payload[3],
                    "currency": act.currency,
                    "source_code": source_code,
                    "first_available": first_available,
                    "run_id": run_id,
                    "ingested_at": ingested_at,
                }
            )
    await _insert_rows(session, CorporateAction, rows)


async def _write_memberships(
    session: AsyncSession,
    memberships: list[MembershipRecord],
    assets: _Assets,
    source_code: str,
    run_id: uuid.UUID,
    ingested_at: datetime,
    stats: WriteStats,
) -> None:
    if not memberships:
        return
    resolved: list[tuple[uuid.UUID, uuid.UUID, MembershipRecord]] = []
    for m in memberships:
        index_id = await assets.resolve(m.index_symbol, m.member_from, "index")
        member_id = await assets.resolve(m.member_symbol, m.member_from, "equity")
        resolved.append((index_id, member_id, m))
    index_ids = list({index_id for index_id, _, _ in resolved})
    state: dict[tuple[Any, ...], dict[datetime, Version]] = {}
    for start in range(0, len(index_ids), CHUNK_SIZE):
        result = await session.execute(
            select(
                IndexMembership.index_asset_id,
                IndexMembership.member_asset_id,
                IndexMembership.member_from,
                IndexMembership.first_available,
                IndexMembership.member_to,
            ).where(
                IndexMembership.index_asset_id.in_(index_ids[start : start + CHUNK_SIZE]),
                IndexMembership.source_code == source_code,
            )
        )
        for row in result.all():
            key = (row[0], row[1], row[2])
            state.setdefault(key, {})[row[3]] = (row[4],)

    rows: list[dict[str, Any]] = []
    for index_id, member_id, m in resolved:
        first_available = max(m.first_available, ingested_at)
        key = (index_id, member_id, m.member_from)
        label = f"{m.member_symbol} in {m.index_symbol} from {m.member_from.isoformat()}"
        if _plan(state, key, first_available, (m.member_to,), label, stats):
            rows.append(
                {
                    "id": uuid.uuid4(),
                    "index_asset_id": index_id,
                    "member_asset_id": member_id,
                    "member_from": m.member_from,
                    "member_to": m.member_to,
                    "source_code": source_code,
                    "first_available": first_available,
                    "run_id": run_id,
                    "ingested_at": ingested_at,
                }
            )
    await _insert_rows(session, IndexMembership, rows)
