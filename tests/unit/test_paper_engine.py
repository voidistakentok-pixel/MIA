from datetime import date
from decimal import Decimal

from mia.paper.engine import Limits, decide, equity

LIMITS = Limits(
    fee_bps=Decimal("10"),
    max_position_fraction=Decimal("0.25"),
    max_drawdown_fraction=Decimal("0.2"),
)
TODAY = date(2026, 1, 10)


def _buy(**over):
    args = dict(
        side="buy",
        quantity=Decimal("10"),
        price=Decimal("100"),
        price_date=TODAY,
        today=TODAY,
        cash=Decimal("100000"),
        held_qty=Decimal("0"),
        avg_cost=None,
        equity_now=Decimal("100000"),
        peak_equity=Decimal("100000"),
        limits=LIMITS,
        halted=False,
    )
    args.update(over)
    return decide(**args)


def test_buy_fills_with_fee_and_sets_cost_basis():
    d = _buy()
    assert d.ok
    assert d.notional == Decimal("1000.0000")
    assert d.fee == Decimal("1.0000")  # 10 bps of 1000
    assert d.new_avg_cost == Decimal("100.1000")


def test_kill_switch_rejects_everything():
    assert _buy(halted=True).reason.startswith("kill switch")


def test_stale_price_is_rejected():
    d = _buy(price_date=date(2026, 1, 1))
    assert not d.ok and d.reason.startswith("stale price")


def test_insufficient_cash_is_rejected():
    d = _buy(cash=Decimal("500"))
    assert not d.ok and d.reason.startswith("insufficient cash")


def test_position_limit_caps_one_name():
    d = _buy(quantity=Decimal("300"))  # 30,000 of 100,000 equity > 25%
    assert not d.ok and "position limit" in d.reason


def test_drawdown_guard_blocks_buys_but_not_sells():
    down = dict(equity_now=Decimal("79000"), peak_equity=Decimal("100000"))
    assert "drawdown guard" in _buy(**down).reason
    sell = decide(
        side="sell",
        quantity=Decimal("5"),
        price=Decimal("100"),
        price_date=TODAY,
        today=TODAY,
        cash=Decimal("0"),
        held_qty=Decimal("5"),
        avg_cost=Decimal("90"),
        equity_now=Decimal("79000"),
        peak_equity=Decimal("100000"),
        limits=LIMITS,
        halted=False,
    )
    assert sell.ok
    assert sell.realized_pnl == Decimal("49.5000")  # 5 * (100 - 90) less 0.5 fee


def test_no_shorting():
    d = decide(
        side="sell",
        quantity=Decimal("1"),
        price=Decimal("100"),
        price_date=TODAY,
        today=TODAY,
        cash=Decimal("0"),
        held_qty=Decimal("0"),
        avg_cost=None,
        equity_now=Decimal("0"),
        peak_equity=Decimal("0"),
        limits=LIMITS,
        halted=False,
    )
    assert not d.ok and "no shorting" in d.reason


def test_equity_marks_holdings():
    assert equity(
        Decimal("50"), [(Decimal("2"), Decimal("10")), (Decimal("1"), Decimal("5"))]
    ) == Decimal("75")
