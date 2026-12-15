"""Paper-trading database operations.

Every order runs in one transaction under a row lock on its account, so two orders can never
both spend the same cash. Prices are the newest stored raw close (Alpaca preferred), so a fill
is a simulated result at a stored close, not a live execution. Nothing here sends an order
to a brokerage.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from mia.db.models import Asset, MarketPrice, PaperAccount, PaperEvent, PaperOrder, PaperPosition
from mia.market.queries import SourceAmbiguousError, choose_source, price_sources, search_listings
from mia.paper.engine import CENT, Decision, Limits, decide, equity

PREFERRED_SOURCE = "ALPACA"
ORDER_LIMIT = 100
EVENT_LIMIT = 50


class PaperError(Exception):
    """A request the paper service refuses. `status` is the HTTP status code to return."""

    def __init__(self, status: int, message: str) -> None:
        self.status = status
        super().__init__(message)


@dataclass(frozen=True)
class Quote:
    price: Decimal
    price_date: date
    source: str


Holding = tuple[PaperPosition, str]  # position and its ticker


def _limits(account: PaperAccount) -> Limits:
    return Limits(
        fee_bps=Decimal(account.fee_bps),
        max_position_fraction=Decimal(account.max_position_fraction),
        max_drawdown_fraction=Decimal(account.max_drawdown_fraction),
    )


async def latest_quote(session: AsyncSession, asset_id: uuid.UUID, now: datetime) -> Quote | None:
    """Newest raw close known at `now` from the preferred source. None when nothing is stored."""
    sources = await price_sources(session, asset_id, now)
    requested = next((src for src in sources if src.upper() == PREFERRED_SOURCE), None)
    try:
        source = choose_source(sources, requested)
    except SourceAmbiguousError as exc:
        raise PaperError(409, f"several price sources hold this stock: {exc.sources}") from exc
    if source is None:
        return None
    stmt = (
        select(MarketPrice.price_date, MarketPrice.close)
        .where(
            MarketPrice.asset_id == asset_id,
            MarketPrice.adjustment == "raw",
            MarketPrice.source_code == source,
            MarketPrice.first_available <= now,
        )
        .order_by(MarketPrice.price_date.desc(), MarketPrice.first_available.desc())
        .limit(1)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return None
    return Quote(Decimal(row.close), row.price_date, source)


async def _equity_asset(session: AsyncSession, symbol: str) -> tuple[uuid.UUID, str]:
    rows = await search_listings(session, symbol=symbol, query=None, limit=50)
    equities = [row for row in rows if row["asset_class"] == "equity"]
    if not equities:
        raise PaperError(404, f"no equity listing for {symbol}")
    if len(equities) > 1:
        raise PaperError(409, f"{symbol} matches {len(equities)} listings")
    return uuid.UUID(equities[0]["asset_id"]), equities[0]["symbol"]


async def _lock_account(session: AsyncSession, account_id: uuid.UUID) -> PaperAccount:
    account = (
        await session.execute(
            select(PaperAccount).where(PaperAccount.id == account_id).with_for_update()
        )
    ).scalar_one_or_none()
    if account is None:
        raise PaperError(404, "no such paper account")
    return account


async def _holdings(session: AsyncSession, account_id: uuid.UUID) -> list[Holding]:
    stmt = (
        select(PaperPosition, Asset.symbol)
        .join(Asset, Asset.id == PaperPosition.asset_id)
        .where(PaperPosition.account_id == account_id)
        .order_by(Asset.symbol)
    )
    return [(pos, symbol) for pos, symbol in (await session.execute(stmt)).all()]


async def _quotes(
    session: AsyncSession, holdings: list[Holding], now: datetime
) -> dict[uuid.UUID, Quote | None]:
    return {pos.asset_id: await latest_quote(session, pos.asset_id, now) for pos, _ in holdings}


def _equity_or_none(
    account: PaperAccount, holdings: list[Holding], quotes: dict[uuid.UUID, Quote | None]
) -> Decimal | None:
    if any(quotes[pos.asset_id] is None for pos, _ in holdings):
        return None
    return equity(
        Decimal(account.cash),
        [(Decimal(pos.quantity), quotes[pos.asset_id].price) for pos, _ in holdings],
    )


async def create_account(
    session: AsyncSession,
    *,
    name: str,
    starting_cash: Decimal,
    fee_bps: Decimal,
    max_position_fraction: Decimal,
    max_drawdown_fraction: Decimal,
    now: datetime,
) -> PaperAccount:
    start = starting_cash.quantize(CENT)
    account = PaperAccount(
        id=uuid.uuid4(),
        name=name,
        starting_cash=start,
        cash=start,
        fee_bps=fee_bps,
        max_position_fraction=max_position_fraction,
        max_drawdown_fraction=max_drawdown_fraction,
        peak_equity=start,
        kill_switch=False,
    )
    session.add(account)
    session.add(
        PaperEvent(
            account_id=account.id,
            kind="account_created",
            detail={"name": name, "starting_cash": str(start), "at": now.isoformat()},
        )
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise PaperError(409, f"an account named {name!r} already exists") from exc
    return account


async def set_kill_switch(
    session: AsyncSession, account_id: uuid.UUID, enabled: bool, now: datetime
) -> PaperAccount:
    account = await _lock_account(session, account_id)
    if account.kill_switch != enabled:
        account.kill_switch = enabled
        session.add(
            PaperEvent(
                account_id=account_id,
                kind="kill_switch_on" if enabled else "kill_switch_off",
                detail={"at": now.isoformat()},
            )
        )
    await session.commit()
    return account


async def place_order(
    session: AsyncSession,
    account_id: uuid.UUID,
    *,
    symbol: str,
    side: str,
    quantity: Decimal,
    now: datetime,
) -> PaperOrder:
    """Fill or reject one simulated order. Rejections are stored too, with the reason."""
    account = await _lock_account(session, account_id)
    asset_id, ticker = await _equity_asset(session, symbol)
    holdings = await _holdings(session, account_id)
    quotes = await _quotes(session, holdings, now)
    if asset_id not in quotes:
        quotes[asset_id] = await latest_quote(session, asset_id, now)
    held = next((pos for pos, _ in holdings if pos.asset_id == asset_id), None)
    equity_now = _equity_or_none(account, holdings, quotes)

    if equity_now is None:
        stale = next(sym for pos, sym in holdings if quotes[pos.asset_id] is None)
        order = _rejected(
            session,
            account,
            asset_id,
            side,
            quantity,
            now,
            f"no current price for held {stale}; the account cannot be valued",
        )
    elif quotes[asset_id] is None:
        order = _rejected(
            session, account, asset_id, side, quantity, now, f"no stored price for {ticker}"
        )
    else:
        quote = quotes[asset_id]
        peak = Decimal(account.peak_equity)
        if equity_now > peak:
            account.peak_equity = equity_now.quantize(CENT)
            peak = equity_now
        decision = decide(
            side=side,
            quantity=quantity,
            price=quote.price,
            price_date=quote.price_date,
            today=now.date(),
            cash=Decimal(account.cash),
            held_qty=Decimal(held.quantity) if held else Decimal(0),
            avg_cost=Decimal(held.avg_cost) if held else None,
            equity_now=equity_now,
            peak_equity=peak,
            limits=_limits(account),
            halted=account.kill_switch,
        )
        if decision.ok:
            order = await _fill(
                session, account, held, asset_id, side, quantity, quote, decision, now
            )
        else:
            order = _rejected(
                session, account, asset_id, side, quantity, now, decision.reason or "rejected"
            )

    await session.commit()
    return order


def _rejected(
    session: AsyncSession,
    account: PaperAccount,
    asset_id: uuid.UUID,
    side: str,
    quantity: Decimal,
    now: datetime,
    reason: str,
) -> PaperOrder:
    order = PaperOrder(
        account_id=account.id,
        asset_id=asset_id,
        side=side,
        quantity=quantity,
        status="rejected",
        reject_reason=reason,
        cash_after=Decimal(account.cash),
        created_at=now,
    )
    session.add(order)
    return order


async def _fill(
    session: AsyncSession,
    account: PaperAccount,
    held: PaperPosition | None,
    asset_id: uuid.UUID,
    side: str,
    quantity: Decimal,
    quote: Quote,
    decision: Decision,
    now: datetime,
) -> PaperOrder:
    fee = decision.fee
    if side == "buy":
        account.cash = (Decimal(account.cash) - decision.notional - fee).quantize(CENT)
        if held is None:
            session.add(
                PaperPosition(
                    account_id=account.id,
                    asset_id=asset_id,
                    quantity=quantity,
                    avg_cost=decision.new_avg_cost,
                )
            )
        else:
            held.quantity = Decimal(held.quantity) + quantity
            held.avg_cost = decision.new_avg_cost
    else:
        account.cash = (Decimal(account.cash) + decision.notional - fee).quantize(CENT)
        remaining = Decimal(held.quantity) - quantity
        if remaining == 0:
            await session.delete(held)
        else:
            held.quantity = remaining
    order = PaperOrder(
        account_id=account.id,
        asset_id=asset_id,
        side=side,
        quantity=quantity,
        status="filled",
        price=quote.price,
        price_date=quote.price_date,
        price_source=quote.source,
        notional=decision.notional,
        fee=fee,
        realized_pnl=decision.realized_pnl,
        cash_after=Decimal(account.cash),
        created_at=now,
    )
    session.add(order)
    return order


async def list_accounts(session: AsyncSession, now: datetime) -> list[dict[str, Any]]:
    accounts = (
        (await session.execute(select(PaperAccount).order_by(PaperAccount.created_at)))
        .scalars()
        .all()
    )
    out = []
    for account in accounts:
        holdings = await _holdings(session, account.id)
        quotes = await _quotes(session, holdings, now)
        total = _equity_or_none(account, holdings, quotes)
        out.append(_summary(account, total, len(holdings)))
    return out


def _summary(account: PaperAccount, total: Decimal | None, positions: int) -> dict[str, Any]:
    return {
        "id": str(account.id),
        "name": account.name,
        "starting_cash": float(account.starting_cash),
        "cash": float(account.cash),
        "equity": float(total) if total is not None else None,
        "positions": positions,
        "kill_switch": account.kill_switch,
        "created_at": account.created_at.isoformat(),
    }


def order_dict(order: PaperOrder, symbol: str) -> dict[str, Any]:
    return {
        "id": str(order.id),
        "symbol": symbol,
        "side": order.side,
        "quantity": float(order.quantity),
        "status": order.status,
        "reject_reason": order.reject_reason,
        "price": float(order.price) if order.price is not None else None,
        "price_date": order.price_date.isoformat() if order.price_date else None,
        "price_source": order.price_source,
        "notional": float(order.notional),
        "fee": float(order.fee),
        "realized_pnl": float(order.realized_pnl) if order.realized_pnl is not None else None,
        "cash_after": float(order.cash_after) if order.cash_after is not None else None,
        "created_at": order.created_at.isoformat(),
    }


async def account_view(session: AsyncSession, account_id: uuid.UUID, now: datetime) -> dict:
    """Full state for the dashboard: holdings, marks, P&L, limits, orders and audit events."""
    account = (
        await session.execute(select(PaperAccount).where(PaperAccount.id == account_id))
    ).scalar_one_or_none()
    if account is None:
        raise PaperError(404, "no such paper account")
    holdings = await _holdings(session, account_id)
    quotes = await _quotes(session, holdings, now)
    total = _equity_or_none(account, holdings, quotes)

    positions = []
    for pos, symbol in holdings:
        quote = quotes[pos.asset_id]
        qty, avg = Decimal(pos.quantity), Decimal(pos.avg_cost)
        value = qty * quote.price if quote else None
        positions.append(
            {
                "symbol": symbol,
                "quantity": float(qty),
                "avg_cost": float(avg),
                "price": float(quote.price) if quote else None,
                "price_date": quote.price_date.isoformat() if quote else None,
                "market_value": float(value) if value is not None else None,
                "unrealized_pnl": float(value - qty * avg) if value is not None else None,
                "weight": float(value / total) if value is not None and total else None,
            }
        )

    orders = (
        await session.execute(
            select(PaperOrder, Asset.symbol)
            .join(Asset, Asset.id == PaperOrder.asset_id)
            .where(PaperOrder.account_id == account_id)
            .order_by(PaperOrder.created_at.desc())
            .limit(ORDER_LIMIT)
        )
    ).all()
    events = (
        (
            await session.execute(
                select(PaperEvent)
                .where(PaperEvent.account_id == account_id)
                .order_by(PaperEvent.created_at.desc())
                .limit(EVENT_LIMIT)
            )
        )
        .scalars()
        .all()
    )
    realized = sum(
        (Decimal(o.realized_pnl) for o, _ in orders if o.realized_pnl is not None),
        Decimal(0),
    )
    peak = Decimal(account.peak_equity)
    drawdown = float(1 - total / peak) if total is not None and peak > 0 else None
    return {
        **_summary(account, total, len(holdings)),
        "peak_equity": float(peak),
        "drawdown": drawdown,
        "realized_pnl": float(realized),
        "limits": {
            "fee_bps": float(account.fee_bps),
            "max_position_fraction": float(account.max_position_fraction),
            "max_drawdown_fraction": float(account.max_drawdown_fraction),
        },
        "positions": positions,
        "orders": [order_dict(o, symbol) for o, symbol in orders],
        "events": [
            {"kind": e.kind, "detail": e.detail, "created_at": e.created_at.isoformat()}
            for e in events
        ],
    }
