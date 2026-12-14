"""Forecasting run and API against PostgreSQL with no economic data. Requires MIA_TEST_DATABASE_URL.

With nothing ingested, every target must be recorded as blocked with its reason, no candidate may
be invented, and the API must report the blocked state.
"""

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.api.app import create_app
from mia.config import Settings
from mia.forecasting.features import TARGETS
from mia.forecasting.runner import run_forecasting
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration


@pytest.fixture
async def env(integration_db_url, tmp_path):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(_env_file=None, database_url=integration_db_url, data_dir=tmp_path)
    app = create_app(settings)
    app.state.engine = engine
    app.state.settings = settings
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            yield client, factory, settings
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


async def test_empty_database_records_every_target_as_blocked(env):
    client, factory, settings = env
    record = await run_forecasting(factory, settings)
    run_id = record["run_id"]

    assert record["passed"] == []
    assert record["rows_persisted"] == {
        "forecast_models": 0,
        "forecast_evaluations": 0,
        "forecasts": 0,
    }
    assert len(record["targets"]) == len(TARGETS)
    assert all(t["status"] == "blocked" and t["reason"] for t in record["targets"])
    assert record["data_mode"] == "latest_vintage"

    runs = (await client.get("/api/forecasting/runs")).json()
    assert runs == []  # no candidate rows were written
    models = (await client.get(f"/api/forecasting/runs/{run_id}/models")).json()
    assert models == []
    detail = (await client.get(f"/api/forecasting/runs/{run_id}")).json()
    assert detail["passed"] == []
    assert all(t["status"] == "blocked" for t in detail["targets"])
