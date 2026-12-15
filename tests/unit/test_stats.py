"""Known-answer tests for the research statistics that gate validation decisions."""

from __future__ import annotations

import math

import numpy as np

from mia.research.multiple_testing import benjamini_hochberg, bonferroni, holm
from mia.research.stats import (
    lead_lag,
    mutual_information,
    ols_hac,
    partial_correlation,
    pearson,
)


def test_benjamini_hochberg_matches_hand_computed_q_values():
    q = benjamini_hochberg([0.01, 0.04, 0.03, 0.5])
    assert np.allclose(q, [0.04, 0.16 / 3, 0.16 / 3, 0.5])


def test_nan_p_values_do_not_count_toward_the_family_size():
    q = benjamini_hochberg([0.01, np.nan, 0.03, 0.5])
    assert math.isnan(q[1])
    # Family of three: 0.01*3, 0.03*3/2, 0.5*3/3 -> 0.03, 0.045, 0.5 (monotone already).
    assert np.allclose([q[0], q[2], q[3]], [0.03, 0.045, 0.5])


def test_holm_is_step_down_and_monotone():
    adj = holm([0.01, 0.04, 0.03, 0.5])
    assert np.allclose(adj, [0.04, 0.09, 0.09, 0.5])


def test_bonferroni_scales_by_the_number_of_tests():
    assert np.allclose(bonferroni([0.01, 0.2]), [0.02, 0.4])


def test_lead_lag_peaks_at_the_planted_lead():
    rng = np.random.default_rng(1)
    x = rng.standard_normal(300)
    y = rng.standard_normal(300)
    y[2:] = x[:-2]  # x(t) is copied into y(t+2): x leads y by two observations
    rows = {int(r["lag"]): r for r in lead_lag(x, y, 3)}
    assert rows[2]["r"] > 0.999
    assert abs(rows[-2]["r"]) < 0.2


def test_pearson_confidence_interval_contains_the_estimate():
    rng = np.random.default_rng(2)
    x = rng.standard_normal(400)
    y = 0.5 * x + rng.standard_normal(400)
    c = pearson(x, y)
    assert c.ci_low < c.r < c.ci_high
    assert c.n == 400


def test_partial_correlation_removes_a_common_driver():
    rng = np.random.default_rng(3)
    c = rng.standard_normal(2000)
    x = c + rng.standard_normal(2000)
    y = c + rng.standard_normal(2000)
    assert pearson(x, y).r > 0.4
    assert abs(partial_correlation(x, y, c).r) < 0.1


def test_hac_regression_recovers_the_slope():
    rng = np.random.default_rng(4)
    x = rng.standard_normal(1000)
    y = 2.0 + 3.0 * x + rng.standard_normal(1000)
    fit = ols_hac(y, x)
    assert abs(fit.coef[0] - 2.0) < 0.1
    assert abs(fit.coef[1] - 3.0) < 0.1
    assert fit.p_hac[1] < 1e-10
    assert 0.8 < fit.r2 < 1.0


def test_mutual_information_detects_dependence_but_not_independence():
    rng = np.random.default_rng(5)
    x = rng.standard_normal(600)
    dependent = mutual_information(x, x + 0.2 * rng.standard_normal(600), permutations=200)
    independent = mutual_information(x, rng.standard_normal(600), permutations=200)
    assert dependent.nats > independent.nats
    assert dependent.p_value < 0.01
    assert independent.p_value > 0.05
