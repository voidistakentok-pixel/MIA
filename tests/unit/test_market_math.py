"""Adjustment and feature arithmetic on in-memory frames. No database needed."""

from datetime import UTC, date, datetime, timedelta

import polars as pl
import pytest

from mia.market.adjust import AdjustmentError, adjust_bars, newest_known
from mia.market.features import REGISTRY, FeatureError, compute_features

T0 = datetime(2024, 1, 10, tzinfo=UTC)
SRC = "ALPACA"


def _bars(rows: list[tuple[date, float, float]], fa: datetime = T0) -> pl.DataFrame:
    """rows: (date, close, volume). Open/high/low are set to close for simplicity."""
    return pl.DataFrame(
        [
            {
                "price_date": d,
                "source_code": SRC,
                "first_available": fa,
                "open": c,
                "high": c,
                "low": c,
                "close": c,
                "volume": v,
            }
            for d, c, v in rows
        ]
    )


def _actions(rows: list[dict]) -> pl.DataFrame:
    base = {"ratio": None, "cash_amount": None, "source_code": SRC, "first_available": T0}
    return pl.DataFrame([{**base, **r} for r in rows])


D1, D2, D3 = date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)


def test_split_and_dividend_hand_checked():
    # Dividend $1 ex 2024-01-03, prior raw close 200 -> factor 0.995 before that date.
    # 4:1 split ex 2024-01-04 -> factor 0.25 before that date and volume x4 before it.
    bars = _bars([(D1, 200.0, 1000.0), (D2, 100.0, 500.0), (D3, 26.0, 500.0)])
    actions = _actions(
        [
            {"action_type": "cash_dividend", "ex_date": D2, "cash_amount": 1.0},
            {"action_type": "split", "ex_date": D3, "ratio": 4.0},
        ]
    )
    out = adjust_bars(bars, actions).sort("price_date")
    assert out["adj_close"].to_list() == pytest.approx([200 * 0.995 * 0.25, 25.0, 26.0])
    assert out["adj_volume"].to_list() == pytest.approx([4000.0, 2000.0, 500.0])
    # Continuity: the latest adjusted close equals the latest raw close.
    assert out["adj_close"][-1] == pytest.approx(out["close"][-1])


def test_action_learned_after_as_of_is_not_applied():
    bars = _bars([(D1, 200.0, 1000.0), (D2, 50.0, 500.0)])
    late = datetime(2024, 6, 1, tzinfo=UTC)
    actions = _actions(
        [{"action_type": "split", "ex_date": D2, "ratio": 4.0, "first_available": late}]
    )
    before = adjust_bars(bars, actions, as_of=datetime(2024, 5, 1, tzinfo=UTC))
    after = adjust_bars(bars, actions, as_of=datetime(2024, 7, 1, tzinfo=UTC))
    assert before["adj_close"].to_list() == [200.0, 50.0]
    assert after["adj_close"].to_list() == pytest.approx([50.0, 50.0])


def test_dividend_at_or_above_prior_close_is_rejected():
    bars = _bars([(D1, 200.0, 1000.0), (D2, 100.0, 500.0)])
    actions = _actions([{"action_type": "cash_dividend", "ex_date": D2, "cash_amount": 300.0}])
    with pytest.raises(AdjustmentError):
        adjust_bars(bars, actions)


def test_newest_known_keeps_latest_version_at_as_of():
    first = _bars([(D1, 10.0, 1.0)], fa=datetime(2024, 1, 5, tzinfo=UTC))
    revised = _bars([(D1, 11.0, 1.0)], fa=datetime(2024, 1, 9, tzinfo=UTC))
    both = pl.concat([first, revised])
    assert newest_known(both, ["price_date"], datetime(2024, 1, 6, tzinfo=UTC))["close"][0] == 10.0
    assert newest_known(both, ["price_date"], datetime(2024, 1, 10, tzinfo=UTC))["close"][0] == 11.0


def test_return_and_average_formulas():
    closes = [100.0, 110.0, 99.0]
    frame = pl.DataFrame(
        {
            "price_date": [date(2024, 1, d) for d in (2, 3, 4)],
            "adj_close": closes,
            "adj_volume": [1.0, 1.0, 1.0],
        }
    )
    out = compute_features(frame, ["ret_1d", "drawdown"])
    assert out["ret_1d"][0] is None
    assert out["ret_1d"][1] == pytest.approx(0.10)
    assert out["ret_1d"][2] == pytest.approx(-0.10)
    assert out["drawdown"].to_list() == pytest.approx([0.0, 0.0, 99.0 / 110.0 - 1.0])


def test_features_have_no_lookahead():
    n = 300
    rows = [
        {
            "price_date": date(2010, 1, 1) + timedelta(days=i),
            "adj_close": 100.0 + ((i * 37) % 11) - 5 + i * 0.1,
            "adj_volume": 1000.0 + (i % 7) * 50,
        }
        for i in range(n)
    ]
    full = pl.DataFrame(rows)
    cut = 250
    codes = list(REGISTRY)
    whole = compute_features(full, codes).head(cut)
    prefix = compute_features(full.head(cut), codes)
    for code in codes:
        assert whole[code].to_list() == pytest.approx(prefix[code].to_list(), nan_ok=True), code


def test_unknown_feature_code_raises():
    frame = pl.DataFrame(
        {"price_date": [date(2024, 1, 2)], "adj_close": [1.0], "adj_volume": [1.0]}
    )
    with pytest.raises(FeatureError):
        compute_features(frame, ["not_a_feature"])
