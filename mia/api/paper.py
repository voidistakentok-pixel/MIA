"""Paper trading: simulated accounts that fill at stored closing prices.

Nothing here reaches a brokerage. Each order is checked against the account's limits and
kill switch; a refused order is still recorded, with the reason. Orders that pass are filled
at the newest stored raw close, so results are hypothetical.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from mia.api.stocks import Session
from mia.db.models import Asset
from mia.paper import service
from mia.paper.service import PaperError

router = APIRouter(prefix="/api/paper", tags=["paper"])

AccountPath = Annotated[uuid.UUID, Path(description="Paper account id")]
MAX_CASH = Decimal("1000000000")
MAX_QUANTITY = Decimal("1000000000")


class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    starting_cash: Decimal = Field(default=Decimal("100000"), gt=0, le=MAX_CASH)
    fee_bps: Decimal = Field(default=Decimal("5"), ge=0, le=100)
    max_position_fraction: Decimal = Field(default=Decimal("0.25"), gt=0, le=1)
    max_drawdown_fraction: Decimal = Field(default=Decimal("0.20"), gt=0, lt=1)

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class OrderIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=16)
    side: Literal["buy", "sell"]
    quantity: Decimal = Field(gt=0, le=MAX_QUANTITY)

    @field_validator("quantity")
    @classmethod
    def _six_places(cls, value: Decimal) -> Decimal:
        if value.as_tuple().exponent < -6:
            raise ValueError("quantity allows at most 6 decimal places")
        return value


class KillSwitchIn(BaseModel):
    enabled: bool


def _now() -> datetime:
    return datetime.now(UTC)


def _guard(exc: PaperError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.get("/accounts")
async def list_accounts(session: Session) -> dict:
    return {"accounts": await service.list_accounts(session, _now())}


@router.post("/accounts", status_code=201)
async def create_account(body: AccountIn, session: Session) -> dict:
    try:
        account = await service.create_account(
            session,
            name=body.name,
            starting_cash=body.starting_cash,
            fee_bps=body.fee_bps,
            max_position_fraction=body.max_position_fraction,
            max_drawdown_fraction=body.max_drawdown_fraction,
            now=_now(),
        )
    except PaperError as exc:
        raise _guard(exc) from exc
    return await service.account_view(session, account.id, _now())


@router.get("/accounts/{account_id}")
async def account(account_id: AccountPath, session: Session) -> dict:
    try:
        return await service.account_view(session, account_id, _now())
    except PaperError as exc:
        raise _guard(exc) from exc


@router.post("/accounts/{account_id}/orders", status_code=201)
async def place_order(account_id: AccountPath, body: OrderIn, session: Session) -> dict:
    """Records the order. A refused order is returned with status "rejected" and a reason."""
    try:
        order = await service.place_order(
            session,
            account_id,
            symbol=body.symbol.strip().upper(),
            side=body.side,
            quantity=body.quantity,
            now=_now(),
        )
    except PaperError as exc:
        raise _guard(exc) from exc
    symbol = await session.scalar(select(Asset.symbol).where(Asset.id == order.asset_id))
    return service.order_dict(order, symbol)


@router.post("/accounts/{account_id}/kill-switch")
async def kill_switch(account_id: AccountPath, body: KillSwitchIn, session: Session) -> dict:
    try:
        await service.set_kill_switch(session, account_id, body.enabled, _now())
        return await service.account_view(session, account_id, _now())
    except PaperError as exc:
        raise _guard(exc) from exc
