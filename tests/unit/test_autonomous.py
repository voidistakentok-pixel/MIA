"""Phase 9 autonomous loop: pure logic on synthetic inputs (test-only fixtures).

The synthetic series exist only to check the mathematics and the decision rules. They are never
stored, never shown as market data, and never used for an output.
"""

from datetime import date, timedelta

import numpy as np
import polars as pl
import pytest
from fastapi.testclient import TestClient

from mia.api.app import create_app
from mia.cli import build_parser
from mia.config import Settings
from mia.research.autonomous.engine import (
    Spec,
    candidates,
    evaluate,
    monitor_outcomes,
    scan_series,
)
from mia.research.autonomous.statuses import (
    AWAITING,
    HYPOTHESIS_STATUSES,
    VALIDATED,
)
from mia.research.discovery import MIN_OBS, UNIVERSE

UNREACHABLE = "postgresql+psycopg://u:p@127.0.0.1:1/none"
VIX, DXY = "FRED.VIXCLS", "FRED.DTWEXBGS"


def _panel(*, n: int, planted: bool, seed: int) -> pl.DataFrame:
    """Daily VIX levels (diff transform) and a dollar-index level (log_diff transform).

    With ``planted``, the dollar index's change tomorrow carries 0.4 of today's VIX change.
    """
    rng = np.random.default_rng(seed)
    dx = rng.standard_normal(n)
    e = rng.standard_normal(n)
    dy = 0.5 * e
    if planted:
        dy[1:] += 0.4 * dx[:-1]
    vix = 20.0 + np.cumsum(dx)
    dxy = 100.0 * np.exp(np.cumsum(0.001 * dy))
    start = date(2010, 1, 4)
    return pl.DataFrame(
        {
            "obs_date": [start + timedelta(days=i) for i in range(n)],
            VIX: vix,
            DXY: dxy,
        }
    ).with_columns(pl.col("obs_date").cast(pl.Date))


def test_candidates_are_every_pair_at_lag_zero_and_both_directions_at_each_lag():
    specs = candidates()
    pairs = len(UNIVERSE) * (len(UNIVERSE) - 1) // 2
    assert len(specs) == pairs * (1 + 2 * 5)
    assert len({s.key for s in specs}) == len(specs)
    assert Spec(VIX, DXY, 1) in specs
    assert Spec(DXY, VIX, 1) in specs
    assert Spec(VIX, DXY, 0) in specs


def test_scan_marks_absent_series_without_inventing_them():
    rows = {r["code"]: r for r in scan_series(_panel(n=200, planted=False, seed=1))}
    assert rows[VIX]["present"] and rows[DXY]["present"]
    assert rows["FRED.DCOILWTICO"]["present"] is False
    assert rows["FRED.DCOILWTICO"]["flagged"] is False
    assert rows["FRED.DCOILWTICO"]["reason"] == "series not ingested"


def test_planted_lagged_relationship_is_validated_and_only_in_its_direction():
    result = evaluate(_panel(n=2500, planted=True, seed=7))
    by_key = {h["hypothesis_key"]: h for h in result["hypotheses"]}

    planted = by_key[f"{VIX}~{DXY}@1"]
    assert planted["status"] == VALIDATED
    assert planted["results"]["holdout"]["passed"] is True
    assert planted["results"]["in_sample"]["r"] > 0.2
    assert planted["experiment"]["design"]["expected_sign"] == 1
    assert planted["events"][-1]["status"] == VALIDATED

    # The reverse direction at the same lag is noise by construction.
    assert by_key[f"{DXY}~{VIX}@1"]["status"] != VALIDATED
    assert result["validated"] >= 1


def test_pure_noise_validates_nothing():
    result = evaluate(_panel(n=2500, planted=False, seed=7))
    assert result["validated"] == 0
    assert result["candidates"] == len(candidates())
    assert all(h["status"] in HYPOTHESIS_STATUSES for h in result["hypotheses"])
    assert all(h["status"] != VALIDATED for h in result["hypotheses"])


def test_short_history_waits_for_data_and_reports_its_real_count():
    result = evaluate(_panel(n=MIN_OBS - 11, planted=True, seed=3))
    by_key = {h["hypothesis_key"]: h for h in result["hypotheses"]}
    pair = by_key[f"{VIX}~{DXY}@1"]
    assert pair["status"] == AWAITING
    joined = result["short_pairs"][f"{VIX}~{DXY}"]
    assert joined < MIN_OBS
    assert pair["historical_sample"]["joined_n"] == joined
    assert f"joined sample {joined} observations" in pair["status_reason"]
    assert result["tested"] == 0
    assert result["validated"] == 0


def _stats(n: int, r: float, p: float) -> dict:
    return {"n": n, "r": r, "p_value": p, "ci_low": None, "ci_high": None, "data_hash": "x"}


def test_monitor_waits_for_enough_new_observations():
    out = monitor_outcomes(
        [{"key": "a", "expected_sign": 1, "stats": _stats(MIN_OBS - 1, 0.9, 1e-9)}]
    )
    assert out[0]["decision"] == "awaiting_data"
    assert out[0]["q_value"] is None


def test_monitor_holds_on_same_sign_and_degrades_on_sign_flip():
    items = [
        {"key": "holds", "expected_sign": 1, "stats": _stats(500, 0.3, 1e-12)},
        {"key": "flips", "expected_sign": 1, "stats": _stats(500, -0.3, 1e-12)},
    ]
    decisions = {o["key"]: o for o in monitor_outcomes(items)}
    assert decisions["holds"]["decision"] == "holding"
    assert decisions["flips"]["decision"] == "degraded"
    assert "sign" in decisions["flips"]["reason"]


def test_monitor_degrades_when_no_longer_significant():
    out = monitor_outcomes([{"key": "weak", "expected_sign": 1, "stats": _stats(500, 0.01, 0.6)}])
    assert out[0]["decision"] == "degraded"
    assert out[0]["q_value"] >= 0.05


@pytest.fixture
def client(tmp_path):
    settings = Settings(_env_file=None, database_url=UNREACHABLE, data_dir=tmp_path)
    with TestClient(create_app(settings)) as c:
        yield c


def test_run_id_must_be_a_uuid(client):
    assert client.get("/api/autonomous/runs/not-a-uuid").status_code == 422


def test_status_filter_is_restricted(client):
    response = client.get("/api/autonomous/hypotheses?status=Profitable")
    assert response.status_code == 422


def test_hypothesis_id_must_be_a_uuid(client):
    assert client.get("/api/autonomous/hypotheses/nope").status_code == 422


def test_cli_exposes_autonomous_actions():
    parser = build_parser()
    for action in ("run", "monitor", "list", "show"):
        args = parser.parse_args(["autonomous", action] + (["x"] if action == "show" else []))
        assert args.action == action
