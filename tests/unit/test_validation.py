from __future__ import annotations

import numpy as np
import pytest

from mia.research.validation import (
    deflated_sharpe,
    downside_ratios,
    expected_max_sharpe,
    probabilistic_sharpe,
    purged_kfold,
    purged_walk_forward,
    rank_ic,
    triple_barrier,
)


def test_walk_forward_training_never_touches_test_labels():
    horizon = 5
    for train, test in purged_walk_forward(1000, n_splits=4, horizon=horizon, min_train=100):
        assert train.max() < test.min() - horizon
        assert np.all(np.diff(test) == 1)


def test_walk_forward_expands_and_covers_tail():
    folds = purged_walk_forward(500, n_splits=3, horizon=0, min_train=100)
    sizes = [train.size for train, _ in folds]
    assert sizes == sorted(sizes)
    assert folds[-1][1][-1] == 499


def test_walk_forward_rejects_too_short_history():
    with pytest.raises(ValueError):
        purged_walk_forward(50, n_splits=3, horizon=0, min_train=100)


def test_purged_kfold_removes_horizon_and_embargo():
    n, horizon, embargo = 100, 3, 2
    for train, test in purged_kfold(n, k=5, horizon=horizon, embargo=embargo):
        lo, hi = test.min(), test.max() + 1
        assert not np.any((train >= lo - horizon) & (train < hi + embargo))
        assert set(train).isdisjoint(set(test))


def test_purged_kfold_without_purge_keeps_neighbours():
    folds = purged_kfold(100, k=4, horizon=0, embargo=0)
    train, test = folds[1]
    assert set(test) - set(train) == set(test)
    assert len(train) == 100 - len(test)


def test_probabilistic_sharpe_is_half_at_benchmark():
    rng = np.random.default_rng(0)
    r = rng.normal(0.0005, 0.01, 2000)
    sr = probabilistic_sharpe(r, benchmark_sr=0.0)["sharpe"]
    out = probabilistic_sharpe(r, benchmark_sr=sr)
    assert out["probability"] == pytest.approx(0.5)


def test_deflated_sharpe_falls_as_trials_grow():
    rng = np.random.default_rng(1)
    r = rng.normal(0.0008, 0.01, 1500)
    own = probabilistic_sharpe(r)["sharpe"]
    few = deflated_sharpe(r, [own, 0.01, -0.01])["probability"]
    many_trials = [own] + list(rng.normal(0.0, 0.02, 400))
    many = deflated_sharpe(r, many_trials)["probability"]
    assert many < few
    assert deflated_sharpe(r, [own])["benchmark_sharpe"] == 0.0


def test_expected_max_sharpe_grows_with_trials():
    assert expected_max_sharpe(1, 1.0) == 0.0
    assert expected_max_sharpe(100, 0.01) > expected_max_sharpe(10, 0.01) > 0


def test_triple_barrier_hits_upper_then_lower_then_timeout():
    close = np.array([100.0, 101.0, 103.0, 99.0, 100.0, 100.5, 100.0])
    vol = np.full_like(close, 0.01)
    out = triple_barrier(close, vol, up_mult=2.0, down_mult=2.0, max_hold=3)
    assert out["label"][0] == 1.0 and out["exit_index"][0] == 2
    assert out["label"][2] == -1.0
    assert out["label"][4] == 0.0 and out["exit_index"][4] == 6


def test_triple_barrier_skips_bars_without_volatility():
    close = np.linspace(100, 110, 20)
    vol = np.full(20, np.nan)
    vol[5] = 0.5
    out = triple_barrier(close, vol, max_hold=2)
    assert np.isnan(out["label"][0])
    assert not np.isnan(out["label"][5])


def test_rank_ic_is_one_for_perfect_signal():
    rng = np.random.default_rng(2)
    f = rng.normal(size=(60, 8))
    out = rank_ic(f, f)
    assert out["mean_ic"] == pytest.approx(1.0)
    assert out["dates"] == 60


def test_rank_ic_skips_thin_dates():
    s = np.full((10, 3), np.nan)
    assert rank_ic(s, s)["mean_ic"] is None


def test_downside_ratios_on_steady_gains_have_no_drawdown():
    r = np.full(252, 0.001)
    out = downside_ratios(r)
    assert out["calmar"] is None
    assert out["sortino"] is None


def test_downside_ratios_report_drawdown_adjusted_return():
    r = np.array([0.1, -0.2, 0.06, 0.06] * 63)
    out = downside_ratios(r)
    assert out["sortino"] is not None and out["sortino"] > 0
    assert out["calmar"] is not None
