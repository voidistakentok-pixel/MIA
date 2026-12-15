"""Dashboard read model against PostgreSQL. Requires MIA_TEST_DATABASE_URL (disposable database).

Every value must trace to a stored row. Empty tables must be reported as gaps, never filled in,
and credentials must appear as presence flags only.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.api.app import create_app
from mia.config import Settings
from mia.db.models import (
    DataQualityCheck,
    DataSourceRegistry,
    EconomicObservation,
    EconomicSeries,
    IngestionRun,
    ResearchReport,
)
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

SECRET = "dashboard-test-secret-value"
FIRST = datetime(2026, 1, 5, tzinfo=UTC)
REVISED = datetime(2026, 2, 5, tzinfo=UTC)


@pytest.fixture
async def env(integration_db_url, tmp_path):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        _env_file=None,
        database_url=integration_db_url,
        data_dir=tmp_path,
        fred_api_key=SecretStr(SECRET),
        alpaca_key_id=None,
        alpaca_secret_key=None,
    )
    app = create_app(settings)
    app.state.engine = engine
    app.state.settings = settings
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            yield client, factory
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


async def _seed_series(factory) -> uuid.UUID:
    """One FRED series with an original value and a later revision of the same obs_date."""
    series_id = uuid.uuid4()
    async with factory() as s:
        s.add(
            DataSourceRegistry(
                id=uuid.uuid4(),
                code="FRED",
                name="FRED",
                license_status="api_key_required",
                integration_status="implemented",
            )
        )
        s.add(
            EconomicSeries(
                id=series_id,
                code="TEST_RATE",
                source_code="FRED",
                source_series_id="TEST_RATE",
                name="Test rate",
                unit="percent",
                frequency="M",
                availability_rule="vintage",
            )
        )
        await s.commit()
    async with factory() as s:
        s.add(
            EconomicObservation(
                series_id=series_id,
                obs_date=date(2025, 12, 1),
                value=Decimal("4.00"),
                first_available=FIRST,
                vintage=FIRST.date(),
                revision_observed=False,
                ingested_at=FIRST,
            )
        )
        s.add(
            EconomicObservation(
                series_id=series_id,
                obs_date=date(2025, 12, 1),
                value=Decimal("4.25"),
                first_available=REVISED,
                vintage=REVISED.date(),
                revision_observed=True,
                ingested_at=REVISED,
            )
        )
        await s.commit()
    return series_id


async def test_status_on_empty_database_reports_gaps_and_no_invented_values(env):
    client, _ = env
    body = (await client.get("/api/dashboard/status")).json()

    assert all(count == 0 for count in body["counts"].values())
    areas = {gap["area"]: gap for gap in body["gaps"]}
    assert areas["Equity and ETF prices"]["state"] == "no_data"
    assert areas["Instrument master"]["state"] == "no_data"
    assert areas["Index membership"]["state"] == "no_data"
    assert areas["Corporate actions"]["state"] == "no_data"
    for area in ("News intelligence", "Geopolitical risk", "Options", "Backtesting"):
        assert areas[area]["state"] == "blocked"
    assert body["sources"] == []
    assert body["hypotheses_by_status"] == {}


async def test_status_reports_a_failed_run_as_a_gap_with_its_message(env):
    client, factory = env
    async with factory() as s:
        s.add(
            DataSourceRegistry(
                id=uuid.uuid4(),
                code="FRED",
                name="FRED",
                license_status="api_key_required",
                integration_status="implemented",
            )
        )
        s.add(
            IngestionRun(
                id=uuid.uuid4(),
                source_code="FRED",
                mode="live",
                status="failed",
                started_at=FIRST,
                finished_at=FIRST,
                error_message="HTTP 503 from upstream",
            )
        )
        await s.commit()

    body = (await client.get("/api/dashboard/status")).json()
    failed = [g for g in body["gaps"] if g["state"] == "failed"]
    assert failed == [
        {"area": "Ingestion: FRED", "state": "failed", "detail": "HTTP 503 from upstream"}
    ]
    source = body["sources"][0]
    assert source["code"] == "FRED"
    assert source["last_run"]["status"] == "failed"
    assert source["credentials_present"] is True


async def test_status_and_settings_never_expose_secret_values(env):
    client, factory = env
    await _seed_series(factory)
    for path in ("/api/dashboard/status", "/api/dashboard/settings"):
        text = (await client.get(path)).text
        assert SECRET not in text, path

    settings_body = (await client.get("/api/dashboard/settings")).json()
    assert settings_body["credentials"]["fred_api_key"] is True
    assert settings_body["credentials"]["alpaca_secret_key"] is False
    assert settings_body["database"]["password"] == "set"
    assert settings_body["providers"][0]["credentials_present"] is True


async def test_series_list_and_detail_return_the_value_known_at_each_instant(env):
    client, factory = env
    await _seed_series(factory)

    listing = (await client.get("/api/dashboard/series", params={"q": "rate"})).json()
    assert listing["count"] == 1
    row = listing["series"][0]
    assert row["code"] == "TEST_RATE"
    assert row["observations"] == 2
    assert row["last_obs_date"] == "2025-12-01"

    before = (
        await client.get(
            "/api/dashboard/series/TEST_RATE",
            params={"as_of": "2026-01-20T00:00:00+00:00"},
        )
    ).json()
    assert len(before["points"]) == 1
    point = before["points"][0]
    assert point["obs_date"] == "2025-12-01"
    assert point["value"] == 4.0
    assert datetime.fromisoformat(point["first_available"]) == FIRST
    assert point["vintage"] == FIRST.date().isoformat()
    assert point["revised"] is False
    assert before["total_points"] == 1

    after = (
        await client.get(
            "/api/dashboard/series/TEST_RATE",
            params={"as_of": "2026-03-01T00:00:00+00:00"},
        )
    ).json()
    assert after["points"][0]["value"] == 4.25
    assert after["revised_points"] == 1


async def test_series_detail_rejects_unknown_codes_and_inverted_ranges(env):
    client, factory = env
    await _seed_series(factory)
    assert (await client.get("/api/dashboard/series/NOPE")).status_code == 404
    response = await client.get(
        "/api/dashboard/series/TEST_RATE", params={"start": "2026-01-01", "end": "2025-01-01"}
    )
    assert response.status_code == 422


async def test_anomalies_on_empty_data_flag_nothing(env):
    client, _ = env
    body = (await client.get("/api/dashboard/anomalies")).json()
    assert body["panel_end"] is None
    assert body["flagged"] == 0
    assert body["rows"] == []
    assert body["thresholds"]["anomaly_z"] > 0


async def test_reports_list_filter_and_detail(env):
    client, factory = env
    report_id = uuid.uuid4()
    async with factory() as s:
        s.add(
            ResearchReport(
                id=report_id,
                kind="autonomous_run",
                title="Yield curve check",
                answer="No stable relationship in the holdout.",
                body={"holdout_p": 0.4},
            )
        )
        await s.commit()

    listing = (await client.get("/api/dashboard/reports", params={"kind": "autonomous_run"})).json()
    assert listing["count"] == 1
    assert listing["reports"][0]["id"] == str(report_id)
    empty = (await client.get("/api/dashboard/reports", params={"kind": "agent_answer"})).json()
    assert empty["count"] == 0

    detail = (await client.get(f"/api/dashboard/reports/{report_id}")).json()
    assert detail["body"] == {"holdout_p": 0.4}
    missing = await client.get(f"/api/dashboard/reports/{uuid.uuid4()}")
    assert missing.status_code == 404


async def test_data_quality_lists_non_passing_checks_inside_the_window(env):
    client, factory = env
    now = datetime.now(UTC)
    async with factory() as s:
        s.add(
            IngestionRun(
                id=uuid.uuid4(),
                source_code="FRED",
                mode="live",
                status="succeeded",
                started_at=now,
            )
        )
        s.add(
            DataQualityCheck(
                check_name="jump",
                status="fail",
                detail={"z": 9.1},
                checked_at=now - timedelta(days=1),
            )
        )
        s.add(
            DataQualityCheck(
                check_name="jump",
                status="pass",
                detail={},
                checked_at=now - timedelta(days=1),
            )
        )
        s.add(
            DataQualityCheck(
                check_name="jump",
                status="fail",
                detail={"z": 1.0},
                checked_at=now - timedelta(days=90),
            )
        )
        await s.commit()

    body = (await client.get("/api/dashboard/data-quality", params={"days": 30})).json()
    assert body["by_check"] == [
        {"check": "jump", "status": "fail", "count": 1},
        {"check": "jump", "status": "pass", "count": 1},
    ]
    assert [issue["detail"] for issue in body["issues"]] == [{"z": 9.1}]
    assert len(body["runs"]) == 1
