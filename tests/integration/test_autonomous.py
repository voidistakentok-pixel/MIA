"""Autonomous research against PostgreSQL with no economic data. Requires MIA_TEST_DATABASE_URL.

With nothing ingested the loop must refuse to run, record the run as failed with its reason, and
never create a hypothesis or an archive record.
"""

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.api.app import create_app
from mia.config import Settings
from mia.research.autonomous.runner import monitor_validated, run_autonomous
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


async def test_empty_database_fails_the_run_with_its_reason(env):
    client, factory, settings = env
    with pytest.raises(RuntimeError, match="no economic observations"):
        await run_autonomous(factory, settings)

    runs = (await client.get("/api/autonomous/runs")).json()
    assert len(runs) == 1
    run = runs[0]
    assert run["status"] == "failed"
    assert "no economic observations" in run["error"]

    detail = (await client.get(f"/api/autonomous/runs/{run['run_id']}")).json()
    assert detail["record"] is None
    assert not (settings.data_dir / "research" / "autonomous").exists()

    assert (await client.get("/api/autonomous/hypotheses")).json() == []


async def test_monitor_with_nothing_validated_checks_nothing(env):
    _, factory, _ = env
    result = await monitor_validated(factory)
    assert result["checked"] == 0
    assert result["checks"] == []
    assert result["decisions"] == {}
