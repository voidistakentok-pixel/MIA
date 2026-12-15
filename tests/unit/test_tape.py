from __future__ import annotations

import numpy as np
import pytest

from mia.market.tape import BAR_LIMIT, MAX_SYMBOLS, SecondTape, trade_second


def _tape() -> SecondTape:
    return SecondTape("key", "secret", stream=False)


def test_trade_second_drops_sub_second_digits() -> None:
    assert trade_second("2026-12-14T14:30:05.123456789Z") == trade_second("2026-12-14T14:30:05Z")
    assert trade_second("2026-12-14T14:30:06Z") - trade_second("2026-12-14T14:30:05Z") == 1


def test_trades_in_one_second_form_one_ohlcv_bar() -> None:
    tape = _tape()
    tape.watch("AAPL")
    tape.add_trade("AAPL", 10.0, 100, "2026-12-14T14:30:05.100Z")
    tape.add_trade("AAPL", 12.0, 50, "2026-12-14T14:30:05.400Z")
    tape.add_trade("AAPL", 9.5, 25, "2026-12-14T14:30:05.900Z")
    tape.add_trade("AAPL", 11.0, 10, "2026-12-14T14:30:05.950Z")
    (bar,) = tape.bars("AAPL")
    assert (bar.open, bar.high, bar.low, bar.close, bar.volume) == (10.0, 12.0, 9.5, 11.0, 185)


def test_late_trade_is_ignored_and_new_seconds_append() -> None:
    tape = _tape()
    tape.watch("MSFT")
    tape.add_trade("MSFT", 1.0, 1, "2026-12-14T14:30:05Z")
    tape.add_trade("MSFT", 2.0, 1, "2026-12-14T14:30:07Z")
    tape.add_trade("MSFT", 9.0, 1, "2026-12-14T14:30:06Z")
    assert [b.time for b in tape.bars("MSFT")] == [
        trade_second("2026-12-14T14:30:05Z"),
        trade_second("2026-12-14T14:30:07Z"),
    ]


def test_bars_are_capped() -> None:
    tape = _tape()
    tape.watch("NVDA")
    base = trade_second("2026-12-14T14:00:00Z")
    for i in range(BAR_LIMIT + 50):
        tape.add_trade("NVDA", 1.0 + i, 1, _iso(base + i))
    bars = tape.bars("NVDA")
    assert len(bars) == BAR_LIMIT
    assert bars[-1].time == base + BAR_LIMIT + 49


def test_symbol_limit_is_enforced() -> None:
    tape = _tape()
    for i in range(MAX_SYMBOLS):
        tape.watch(f"S{i}")
    tape.watch("S0")  # already streaming: no error
    with pytest.raises(ValueError):
        tape.watch("ONE-TOO-MANY")


def _iso(epoch: int) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_second_closes_forward_fill_quiet_seconds() -> None:
    from mia.api.stocks import _second_closes
    from mia.market.tape import Bar

    bars = [Bar(100, 1, 1, 1, 1.0, 1), Bar(103, 2, 2, 2, 2.0, 1)]
    grid, closes = _second_closes(bars)
    assert list(grid) == [100, 101, 102, 103]
    np.testing.assert_array_equal(closes, [1.0, 1.0, 1.0, 2.0])
