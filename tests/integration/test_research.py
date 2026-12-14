"""Research run and API against PostgreSQL with no economic data. Requires MIA_TEST_DATABASE_URL.

With nothing ingested, every analysis must be recorded as blocked with its reason. No result may be
invented, and the API must report the blocked state rather than an empty success.
"""

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.api.app import create_app
from mia.config import Settings
from mia.research.cross_asset import PAIRS
from mia.research.runner import run_research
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


async def test_empty_database_records_every_analysis_as_blocked(env):
    client, factory, settings = env
    record = await run_research(factory, settings)
    run_id = record["run_id"]

    assert record["codes_missing"]  # nothing is ingested
    assert record["equity_price_assets"] == 0
    assert record["analyses"]["regimes_stress"]["status"] == "blocked"
    assert record["analyses"]["regimes_macro"]["status"] == "blocked"
    assert record["analyses"]["technical"]["status"] == "blocked"
    assert record["analyses"]["event_study"]["status"] == "blocked"
    assert record["rows_persisted"]["market_regimes"] == 0
    assert record["analyses"]["cross_asset"]["computed"] == []
    assert len(record["analyses"]["cross_asset"]["blocked"]) >= len(PAIRS)

    relationships = (await client.get(f"/api/research/runs/{run_id}/relationships")).json()
    assert len(relationships) == record["rows_persisted"]["asset_relationships"]
    assert len(relationships) == len(record["analyses"]["cross_asset"]["blocked"])
    assert all(r["status"] == "blocked" for r in relationships)
    assert all(r["verdict"] is None and r["correlation"] is None for r in relationships)
    assert all(r["payload"]["reason"] for r in relationships)

    regimes = (await client.get(f"/api/research/runs/{run_id}/regimes")).json()
    assert regimes == []


async def test_run_is_listed_and_its_record_is_served(env):
    client, factory, settings = env
    record = await run_research(factory, settings)
    runs = (await client.get("/api/research/runs")).json()
    assert [r["run_id"] for r in runs] == [record["run_id"]]
    assert runs[0]["relationship_rows"] == record["rows_persisted"]["asset_relationships"]

    served = (await client.get(f"/api/research/runs/{record['run_id']}")).json()
    assert served["run_id"] == record["run_id"]
    assert served["data_mode"] == "latest_vintage"
    assert served["analyses"]["regimes_macro"]["status"] == "blocked"


async def test_relationships_kind_filter_reaches_the_database(env):
    client, factory, settings = env
    record = await run_research(factory, settings)
    discoveries = await client.get(
        f"/api/research/runs/{record['run_id']}/relationships?kind=discovery"
    )
    assert discoveries.status_code == 200
    assert discoveries.json() == []
