"""Phase 4 research laboratory: pure functions on synthetic inputs (test-only fixtures).

Synthetic series here exist only to check the mathematics and the record format. They are never
stored, never shown as market data, and never used for an output.
"""

import json
import math
import uuid
from datetime import date, timedelta

import numpy as np
import polars as pl
import pytest
from fastapi.testclient import TestClient

from mia.api.app import create_app
from mia.cli import build_parser
from mia.config import Settings
from mia.research.cross_asset import PAIRS, run_cross_asset
from mia.research.regimes import fit_stress_regimes, macro_rule_regimes
from mia.research.runner import (
    _finite,
    _jsonable,
    _missing,
    equity_codes,
    research_codes,
)

UNREACHABLE = "postgresql+psycopg://u:p@127.0.0.1:1/none"


def test_jsonable_turns_nan_and_infinity_into_null_and_numpy_into_python():
    out = _jsonable({"a": float("nan"), "b": [np.float64(1.5), np.int64(3), float("inf")]})
    assert out == {"a": None, "b": [1.5, 3, None]}
    assert json.dumps(out)  # strictly serialisable


def test_finite_rejects_bools_and_non_finite_values():
    assert _finite(0.25) == 0.25
    assert _finite(float("nan")) is None
    assert _finite(True) is None
    assert _finite(None) is None


def test_research_codes_cover_every_analysis_input_once():
    codes = research_codes()
    assert codes == sorted(set(codes))
    assert {"FRED.VIXCLS", "FRED.BAMLH0A0HYM2", "FRED.DTWEXBGS"} <= set(codes)
    assert {"BLS.CPI.NSA", "BLS.UNRATE"} <= set(codes)
    assert not any(c.startswith("EQUITY.") for c in codes)


def test_equity_pairs_read_adjusted_closes_and_no_template_is_blocked():
    assert equity_codes() == ["EQUITY.SPY.ADJ_CLOSE", "EQUITY.XLK.ADJ_CLOSE"]
    keys = {p.key for p in PAIRS}
    assert {"equity_index_vs_ust10y", "equity_vs_hy_oas", "sector_vs_index"} <= keys


def test_equity_pairs_are_computed_when_their_legs_are_present():
    rng = np.random.default_rng(7)
    dates = [date(2020, 1, 1) + timedelta(days=i) for i in range(400)]
    frame = pl.DataFrame({"obs_date": dates})
    for code in ("EQUITY.SPY.ADJ_CLOSE", "EQUITY.XLK.ADJ_CLOSE"):
        frame = frame.with_columns(
            pl.Series(code, 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 400))))
        )
    for code in ("UST.YC.10Y", "FRED.BAMLH0A0HYM2", "FRED.VIXCLS"):
        frame = frame.with_columns(pl.Series(code, 3 + np.cumsum(rng.normal(0, 0.05, 400))))
    missing = [c for p in PAIRS for c in (p.left, p.right, p.condition) if c not in frame.columns]
    out = run_cross_asset(frame, missing_codes=missing)
    computed = {r["key"] for r in out["computed"]}
    assert {"equity_index_vs_ust10y", "equity_vs_hy_oas", "sector_vs_index"} <= computed
    assert not [b for b in out["blocked"] if b["key"].startswith(("equity_", "sector_"))]


def test_missing_reports_absent_and_all_null_columns():
    frame = pl.DataFrame(
        {"obs_date": [date(2024, 1, 1), date(2024, 1, 2)], "A": [1.0, None], "B": [None, None]}
    )
    assert _missing(frame, ["A", "B", "C"]) == ["B", "C"]


def _synthetic_stress_panel(n: int = 720) -> pl.DataFrame:
    """Two regimes: calm (low VIX, tight OAS) then stress (high VIX, wide OAS), with noise."""
    rng = np.random.default_rng(7)
    start = date(2023, 1, 2)
    dates = [start + timedelta(days=i) for i in range(n)]
    half = n // 2
    vix = np.concatenate([rng.normal(13, 1, half), rng.normal(32, 4, n - half)]).clip(min=5)
    oas = np.concatenate([rng.normal(3.5, 0.2, half), rng.normal(7.5, 0.8, n - half)]).clip(min=1)
    usd = np.exp(np.cumsum(rng.normal(0, 0.002, n))) * 100
    return pl.DataFrame(
        {
            "obs_date": dates,
            "FRED.VIXCLS": vix,
            "FRED.BAMLH0A0HYM2": oas,
            "FRED.DTWEXBGS": usd,
        }
    )


def test_stress_regimes_separate_calm_from_stress_and_declare_retrospective_use():
    result = fit_stress_regimes(_synthetic_stress_panel())
    assert result["model"] == "gaussian_hmm_v1"
    assert "not a real-time" in result["warning"]
    assert result["chosen_k"] in (2, 3)
    assert set(result["k_by_bic"]) == {"2", "3"}
    rows = result["rows"]
    assert len(rows) > 0
    assert all(0.0 <= r["probability"] <= 1.0 for r in rows)
    labels = [r["label"] for r in rows]
    first_calm = sum(1 for lab in labels[:300] if lab == "calm") / 300
    tail_calm = sum(1 for lab in labels[-300:] if lab == "calm") / 300
    assert first_calm > 0.8
    assert tail_calm < 0.1  # the stressed half is never labelled calm
    assert math.isclose(sum(s["share"] for s in result["states"]), 1.0, rel_tol=1e-9)


def test_macro_rules_apply_fixed_thresholds_and_sahm_trigger():
    months = [date(2020 + i // 12, i % 12 + 1, 1) for i in range(30)]
    # CPI is 100 for the first year and 104 after, so year-on-year inflation is 4% from month 12.
    cpi = [100.0] * 12 + [104.0] * 18
    cpi_frame = pl.DataFrame({"date": months, "value": cpi})
    # Unemployment steps from 4.0 to 4.8 at month 20. The 3-month average is 4.53 at month 21,
    # 0.53 above its 12-month low, so the Sahm trigger fires from month 21. The Sahm measure needs
    # 12 prior averages, so the joined series starts at month 14.
    ur = [4.0] * 20 + [4.8] * 10
    ur_frame = pl.DataFrame({"date": months, "value": ur})
    result = macro_rule_regimes(cpi_frame, ur_frame)
    by_date = {r["date"]: r for r in result["rows"]}
    assert months[13].isoformat() not in by_date
    assert by_date[months[14].isoformat()]["inflation_band"] == "high"
    assert by_date[months[14].isoformat()]["labour"] == "no_trigger"
    assert by_date[months[20].isoformat()]["labour"] == "no_trigger"
    assert by_date[months[21].isoformat()]["labour"] == "sahm_triggered"
    assert result["thresholds"]  # thresholds are reported, not hidden


@pytest.fixture
def client(tmp_path):
    settings = Settings(_env_file=None, database_url=UNREACHABLE, data_dir=tmp_path)
    with TestClient(create_app(settings)) as c:
        yield c


def test_run_record_is_served_from_the_research_directory(client, tmp_path):
    run_id = uuid.uuid4()
    record_dir = tmp_path / "research"
    record_dir.mkdir()
    (record_dir / f"{run_id}.json").write_text(json.dumps({"run_id": str(run_id)}))
    response = client.get(f"/api/research/runs/{run_id}")
    assert response.status_code == 200
    assert response.json() == {"run_id": str(run_id)}


def test_missing_run_record_answers_404(client):
    assert client.get(f"/api/research/runs/{uuid.uuid4()}").status_code == 404


def test_run_id_must_be_a_uuid(client):
    assert client.get("/api/research/runs/not-a-uuid").status_code == 422


def test_relationship_kind_is_restricted(client):
    run_id = uuid.uuid4()
    assert client.get(f"/api/research/runs/{run_id}/relationships?kind=strategy").status_code == 422


def test_cli_exposes_research_run_and_list():
    parser = build_parser()
    assert parser.parse_args(["research", "run"]).action == "run"
    assert parser.parse_args(["research", "list", "--limit", "5"]).limit == 5
