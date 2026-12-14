"""User-supplied CSV files end to end: run_live, PostgreSQL, replay. Needs MIA_TEST_DATABASE_URL."""

import uuid
from datetime import date

import pytest
from alembic import command
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.config import Settings
from mia.db.models import CorporateAction, DataSourceRegistry, IndexMembership
from mia.ingestion.base import FetchOptions, registry
from mia.ingestion.raw_store import RawStore
from mia.ingestion.runner import run_live, run_replay
from mia.ingestion.sources import manual  # noqa: F401  (registers the adapters)
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

ACTIONS = "symbol,action_type,ex_date,ratio,cash_amount\nAAPL,split,2020-08-31,4,\n"
MEMBERSHIP = "index_symbol,member_symbol,member_from\nSPX,AAPL,2000-01-01\n"


@pytest.fixture
async def sessions(integration_db_url):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        for code in ("MANUAL_ACTIONS", "MANUAL_MEMBERSHIP"):
            cls = registry.get(code)
            s.add(
                DataSourceRegistry(
                    id=uuid.uuid4(),
                    code=code,
                    name=cls.name,
                    license_status=cls.license_status,
                    integration_status="implemented",
                )
            )
        await s.commit()
    try:
        yield factory
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


async def _count(factory, model) -> int:
    async with factory() as s:
        return (await s.execute(select(func.count()).select_from(model))).scalar_one()


async def test_manual_actions_and_membership_round_trip(sessions, tmp_path):
    settings = Settings()
    raw = RawStore(tmp_path / "raw")
    actions_file = tmp_path / "actions.csv"
    members_file = tmp_path / "members.csv"
    actions_file.write_text(ACTIONS)
    members_file.write_text(MEMBERSHIP)
    window = FetchOptions(date(2000, 1, 1), date(2026, 1, 1))

    adapter = registry.get("MANUAL_ACTIONS")(settings)
    first = await run_live(
        adapter, sessions, raw, FetchOptions(window.start, window.end, (str(actions_file),))
    )
    assert first.status == "succeeded", first.error
    assert await _count(sessions, CorporateAction) == 1

    # The same file again changes nothing.
    again = await run_live(
        adapter, sessions, raw, FetchOptions(window.start, window.end, (str(actions_file),))
    )
    assert again.status == "succeeded" and again.inserted_count == 0
    assert await _count(sessions, CorporateAction) == 1

    members = registry.get("MANUAL_MEMBERSHIP")(settings)
    run = await run_live(
        members, sessions, raw, FetchOptions(window.start, window.end, (str(members_file),))
    )
    assert run.status == "succeeded", run.error
    assert await _count(sessions, IndexMembership) == 1

    # Replay rebuilds the same rows from the stored bytes, without the original file.
    actions_file.unlink()
    replay = await run_replay(
        lambda code: registry.get(code)(settings), sessions, raw, first.run_id
    )
    assert replay.status == "succeeded", replay.error
    assert await _count(sessions, CorporateAction) == 1


async def test_bad_row_fails_run_and_writes_nothing(sessions, tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("symbol,action_type,ex_date,ratio,cash_amount\nAAPL,split,2020-08-31,,\n")
    adapter = registry.get("MANUAL_ACTIONS")(Settings())
    run = await run_live(
        adapter,
        sessions,
        RawStore(tmp_path / "raw"),
        FetchOptions(date(2000, 1, 1), date(2026, 1, 1), (str(bad),)),
    )
    assert run.status == "failed"
    assert "split needs ratio" in (run.error or "")
    assert await _count(sessions, CorporateAction) == 0
