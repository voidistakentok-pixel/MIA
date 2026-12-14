"""Agent run and API against PostgreSQL with no market, macro or company data. Requires
MIA_TEST_DATABASE_URL.

With nothing ingested, no claim may be accepted, every agent must say what it lacks, and the run
must still be stored with its trace and a report, so that the empty answer is itself auditable.
"""

import pytest
from alembic import command
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.agents.orchestrator import get_run, list_runs, run_question
from mia.agents.roster import ROSTER
from mia.api.app import create_app
from mia.config import Settings
from mia.db.models import AgentOutput, AgentRun, ResearchMemory, ResearchReport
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
            yield client, factory
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


async def test_empty_database_gives_an_honest_stored_answer(env):
    client, factory = env
    result = await run_question(factory, "What is the inflation trend in CPI?")

    assert result.status == "completed"
    assert result.body["accepted"] == []
    assert "No claim passed validation" in result.answer
    assert result.body["gaps"], "missing data must be stated as gaps"
    assert result.report_id is not None

    async with factory() as session:
        run = await session.get(AgentRun, result.run_id)
        assert run is not None and run.status == "completed"
        assert run.selected_agents[-1] == "independent_validation"
        outputs = (
            (await session.execute(select(AgentOutput).where(AgentOutput.run_id == run.id)))
            .scalars()
            .all()
        )
        assert {o.agent_code for o in outputs} == set(run.selected_agents)
        assert all(o.status in ("completed", "blocked") for o in outputs)
        memories = await session.scalar(select(func.count()).select_from(ResearchMemory))
        assert memories == 1
        reports = await session.scalar(select(func.count()).select_from(ResearchReport))
        assert reports == 1

    record = await get_run(factory, result.run_id)
    assert record is not None and record["status"] == "completed"
    assert [r["run_id"] for r in await list_runs(factory)] == [str(result.run_id)]


async def test_api_ask_roster_runs_and_memory(env):
    client, _ = env

    roster = (await client.get("/api/agents/roster")).json()
    assert [a["code"] for a in roster] == [a.spec.code for a in ROSTER]

    question = "Which macro events are upcoming?"
    ask = await client.post("/api/agents/ask", json={"question": question})
    assert ask.status_code == 200
    body = ask.json()
    assert body["status"] == "completed"
    assert "event_intelligence" in body["body"]["plan"]["agents"]

    detail = await client.get(f"/api/agents/runs/{body['run_id']}")
    assert detail.status_code == 200 and detail.json()["status"] == "completed"
    assert (await client.get("/api/agents/runs")).json()[0]["run_id"] == body["run_id"]

    memory = await client.get("/api/agents/memory", params={"q": "upcoming macro events"})
    assert memory.status_code == 200
    hits = memory.json()
    assert hits and "not evidence" in hits[0]["note"]


async def test_api_rejects_empty_question_and_unknown_run(env):
    client, _ = env
    short = await client.post("/api/agents/ask", json={"question": "hi"})
    assert short.status_code == 422
    missing = await client.get("/api/agents/runs/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404
