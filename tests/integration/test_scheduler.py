"""Scheduler against PostgreSQL: run ordering, retries, busy checks and stale-run recovery.

Requires MIA_TEST_DATABASE_URL (disposable database). The provider call is replaced by a fake.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from mia.config import Settings
from mia.db.models import IngestionRun
from mia.ingestion import scheduler
from mia.ingestion.base import FetchOptions, SourceAdapter, registry
from mia.ingestion.raw_store import RawStore
from mia.ingestion.runner import RunSummary
from mia.ingestion.scheduler import recover_interrupted, run_schedule, run_source
from tests.integration.test_database import _alembic

pytestmark = pytest.mark.integration

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
OPTIONS = FetchOptions(start=NOW.date() - timedelta(days=30), end=NOW.date())


class _Fake(SourceAdapter):
    code = "FAKE_SCHED"
    name = "Fake scheduled"
    base_url = "https://example.invalid"

    async def fetch(self, http, options):
        return []

    def parse(self, payloads, ctx):
        raise NotImplementedError


class _Locked(_Fake):
    code = "FAKE_LOCKED"
    required_settings = ("contact_email",)


class _Other(_Fake):
    code = "FAKE_OTHER"


@pytest.fixture
async def session_factory(integration_db_url):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_async_engine(integration_db_url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
        command.downgrade(cfg, "base")


def _settings(tmp_path, **overrides) -> Settings:
    base = {
        "_env_file": None,
        "database_url": "postgresql+psycopg://u:p@127.0.0.1:1/none",
        "data_dir": tmp_path / "data",
        "contact_email": "",
    }
    base.update(overrides)
    return Settings(**base)


def _run_row(source: str, status: str, started_at: datetime) -> IngestionRun:
    return IngestionRun(
        id=uuid.uuid4(),
        source_code=source,
        mode="live",
        status=status,
        started_at=started_at,
        options={},
    )


def _summary(source: str, status: str, conflicts: int = 0) -> RunSummary:
    return RunSummary(
        run_id=uuid.uuid4(),
        source_code=source,
        mode="live",
        status=status,
        conflict_count=conflicts,
        error=None if status == "succeeded" else "boom",
    )


def _scripted(outcomes):
    """A fake run that returns the scripted summaries in order and records each call."""
    calls = []

    async def run(adapter, sessions, raw_store, options):
        calls.append(adapter.code)
        return outcomes[len(calls) - 1]

    return run, calls


def _recorder():
    delays = []

    async def sleep(seconds):
        delays.append(seconds)

    return sleep, delays


async def _run_source(factory, tmp_path, run, sleep, *, retries=2, backoff=10.0):
    return await run_source(
        _Fake(_settings(tmp_path)),
        sessions=factory,
        raw_store=RawStore(tmp_path / "raw"),
        options=OPTIONS,
        now=NOW,
        retries=retries,
        backoff=backoff,
        stale_after=timedelta(hours=3),
        run=run,
        sleep=sleep,
    )


async def test_recover_closes_only_runs_older_than_the_stale_window(session_factory):
    old = _run_row("FRED", "running", NOW - timedelta(hours=5))
    fresh = _run_row("FRED", "running", NOW - timedelta(minutes=1))
    done = _run_row("FRED", "succeeded", NOW - timedelta(hours=5))
    async with session_factory() as s:
        s.add_all([old, fresh, done])
        await s.commit()

    closed = await recover_interrupted(session_factory, now=NOW, stale_after=timedelta(hours=3))

    assert closed == 1
    async with session_factory() as s:
        rows = {r.id: r for r in (await s.execute(select(IngestionRun))).scalars()}
    assert rows[old.id].status == "failed"
    assert rows[old.id].error_message == scheduler.INTERRUPTED
    assert rows[old.id].finished_at == NOW
    assert rows[fresh.id].status == "running"
    assert rows[done.id].status == "succeeded"


async def test_failed_fetch_is_retried_with_doubling_backoff(session_factory, tmp_path):
    run, calls = _scripted(
        [
            _summary("FAKE_SCHED", "failed"),
            _summary("FAKE_SCHED", "failed"),
            _summary("FAKE_SCHED", "succeeded"),
        ]
    )
    sleep, delays = _recorder()

    result = await _run_source(session_factory, tmp_path, run, sleep, retries=2, backoff=10.0)

    assert result.status == "succeeded"
    assert len(calls) == 3
    assert delays == [10.0, 20.0]


async def test_gives_up_after_the_retry_budget(session_factory, tmp_path):
    run, calls = _scripted([_summary("FAKE_SCHED", "failed")] * 2)
    sleep, _ = _recorder()

    result = await _run_source(session_factory, tmp_path, run, sleep, retries=1)

    assert result.status == "failed"
    assert len(calls) == 2


async def test_write_conflict_is_not_retried(session_factory, tmp_path):
    run, calls = _scripted([_summary("FAKE_SCHED", "failed", conflicts=1)])
    sleep, delays = _recorder()

    result = await _run_source(session_factory, tmp_path, run, sleep, retries=3)

    assert result.conflict_count == 1
    assert len(calls) == 1
    assert delays == []


async def test_source_with_a_live_run_is_skipped(session_factory, tmp_path):
    async with session_factory() as s:
        s.add(_run_row("FAKE_SCHED", "running", NOW - timedelta(minutes=5)))
        await s.commit()
    run, calls = _scripted([_summary("FAKE_SCHED", "succeeded")])
    sleep, _ = _recorder()

    result = await _run_source(session_factory, tmp_path, run, sleep)

    assert result is None
    assert calls == []


async def test_stale_running_row_does_not_block_a_source(session_factory, tmp_path):
    async with session_factory() as s:
        s.add(_run_row("FAKE_SCHED", "running", NOW - timedelta(hours=10)))
        await s.commit()
    run, calls = _scripted([_summary("FAKE_SCHED", "succeeded")])
    sleep, _ = _recorder()

    result = await _run_source(session_factory, tmp_path, run, sleep)

    assert result.status == "succeeded"
    assert len(calls) == 1


async def test_run_once_runs_available_sources_and_skips_locked_ones(
    session_factory, tmp_path, monkeypatch
):
    monkeypatch.setattr(registry, "adapters", {_Fake.code: _Fake, _Locked.code: _Locked})

    async def run(adapter, sessions, raw_store, options):
        return _summary(adapter.code, "succeeded")

    sleep, _ = _recorder()
    report = await run_schedule(
        session_factory,
        _settings(tmp_path),
        RawStore(tmp_path / "raw"),
        once=True,
        run=run,
        sleep=sleep,
    )

    assert [r.source_code for r in report.runs] == ["FAKE_SCHED"]
    assert report.errors == {}


async def test_one_source_raising_does_not_stop_the_others(session_factory, tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "adapters", {_Fake.code: _Fake, _Other.code: _Other})

    async def run(adapter, sessions, raw_store, options):
        if adapter.code == "FAKE_SCHED":
            raise RuntimeError("provider exploded")
        return _summary(adapter.code, "succeeded")

    sleep, _ = _recorder()
    report = await run_schedule(
        session_factory,
        _settings(tmp_path),
        RawStore(tmp_path / "raw"),
        once=True,
        run=run,
        sleep=sleep,
    )

    assert report.errors == {"FAKE_SCHED": "RuntimeError: provider exploded"}
    assert [r.source_code for r in report.runs] == ["FAKE_OTHER"]
