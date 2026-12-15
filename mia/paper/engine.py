"""Pure paper-trading rules: fills, fees, position limits, drawdown guard and kill switch.

Nothing here touches the database or a brokerage. A fill is a simulated result at the last
stored raw close, with a flat fee. Sells never create a short position.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

BPS = Decimal(10_000)
CENT = Decimal("0.0001")
STALE_DAYS = 5
SIDES = ("buy", "sell")


@dataclass(frozen=True)
class Limits:
    fee_bps: Decimal
    max_position_fraction: Decimal
    max_drawdown_fraction: Decimal


@dataclass(frozen=True)
class Decision:
    ok: bool
    reason: str | None = None
    notional: Decimal = Decimal(0)
    fee: Decimal = Decimal(0)
    realized_pnl: Decimal | None = None
    new_avg_cost: Decimal | None = None


def equity(cash: Decimal, holdings: Iterable[tuple[Decimal, Decimal]]) -> Decimal:
    """Cash plus each holding's quantity times its mark."""
    return cash + sum((qty * mark for qty, mark in holdings), Decimal(0))


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT)


def decide(
    *,
    side: str,
    quantity: Decimal,
    price: Decimal,
    price_date: date,
    today: date,
    cash: Decimal,
    held_qty: Decimal,
    avg_cost: Decimal | None,
    equity_now: Decimal,
    peak_equity: Decimal,
    limits: Limits,
    halted: bool,
) -> Decision:
    """Check one order against the account state. Checks run in a fixed order and the first
    failure is the reason reported."""
    if side not in SIDES:
        return Decision(False, f"unknown side: {side}")
    if quantity <= 0:
        return Decision(False, "quantity must be positive")
    if halted:
        return Decision(False, "kill switch is engaged; the account accepts no orders")
    age = (today - price_date).days
    if age > STALE_DAYS:
        return Decision(False, f"stale price: last stored close is {price_date.isoformat()}")

    notional = _money(quantity * price)
    fee = _money(notional * limits.fee_bps / BPS)

    if side == "buy":
        if peak_equity > 0 and equity_now <= peak_equity * (1 - limits.max_drawdown_fraction):
            return Decision(False, "drawdown guard: new buys are blocked at the drawdown limit")
        cost = notional + fee
        if cost > cash:
            return Decision(False, f"insufficient cash: need {cost}, have {_money(cash)}")
        value_after = (held_qty + quantity) * price
        if equity_now > 0 and value_after > equity_now * limits.max_position_fraction:
            share = value_after / equity_now
            return Decision(
                False,
                f"position limit: would be {share:.1%} of equity, "
                f"maximum is {limits.max_position_fraction:.0%}",
            )
        basis = held_qty * (avg_cost or Decimal(0)) + cost
        new_avg = (basis / (held_qty + quantity)).quantize(CENT)
        return Decision(True, None, notional, fee, None, new_avg)

    if quantity > held_qty:
        return Decision(False, f"cannot sell {quantity}: only {held_qty} held (no shorting)")
    realized = _money(quantity * (price - (avg_cost or price)) - fee)
    return Decision(True, None, notional, fee, realized, None)
