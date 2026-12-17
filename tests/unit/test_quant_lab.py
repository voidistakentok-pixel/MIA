import numpy as np
import pytest

from mia.research.quant_lab.engine import Spec, block_summary, rademacher, ras_sharpe, roll_spread
from mia.research.quant_lab.run import DSR_GATE, ES, passes_gate


def test_roll_spread_zero_for_trending_prices():
    close = np.linspace(100.0, 200.0, 200)
    assert roll_spread(close) == pytest.approx(0.0, abs=1e-12)


def test_roll_spread_positive_for_bid_ask_bounce():
    rng = np.random.default_rng(1)
    mid = 100 + np.cumsum(rng.normal(0, 0.01, 2000))
    bounce = mid + 0.05 * rng.choice([-1, 1], 2000)
    assert roll_spread(bounce) > 0


def test_block_summary_flat_position_has_zero_return():
    s = block_summary(np.zeros(252), np.zeros(252))
    assert s["total_return"] == 0.0
    assert s["sharpe"] == 0.0


def test_ras_penalty_is_strictly_below_observed():
    assert ras_sharpe(0.05, 0.01, 1000, 8) < 0.05


def test_rademacher_grows_with_more_candidates():
    rng = np.random.default_rng(2)
    x = rng.normal(0, 0.01, (500, 2))
    many = rng.normal(0, 0.01, (500, 40))
    assert rademacher(many, n_sims=500) > rademacher(x, n_sims=500)


def test_spec_key_is_stable():
    assert Spec().key() == Spec().key()


def test_gate_rejects_negative_validate_sharpe():
    chosen = {
        "validate": {"sharpe": -0.2},
        "dsr": {"probability": 0.99},
        "ras": {"adjusted_sharpe_per_period": 0.1},
    }
    ok, why = passes_gate(chosen)
    assert not ok and "not positive" in why


def test_gate_requires_dsr_threshold():
    chosen = {
        "validate": {"sharpe": 0.8},
        "dsr": {"probability": DSR_GATE - 0.01},
        "ras": {"adjusted_sharpe_per_period": 0.1},
    }
    ok, why = passes_gate(chosen)
    assert not ok and "DSR" in why


def test_protocols_do_not_overlap():
    assert ES.develop[1] < ES.validate[0]
    assert ES.validate[1] < ES.holdout[0]
