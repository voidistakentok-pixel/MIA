"""Scheduled live ingestion.

``run_schedule`` runs every source whose adapter is available once at start, then again every
``schedule_interval_hours``. A failed fetch or parse is retried with exponential backoff. A write
conflict is not retried: it needs a person to read ``data_quality_checks``. Runs that a stopped
process left in ``running`` are closed as ``failed`` before the first job, so the run table never
claims work that is not happening.

One scheduler process runs one job at a time. A source that already has a live ``running`` row
(for example from a second scheduler or a manual ``mia ingest``) is skipped for that cycle.
Re-running a window is safe: the bitemporal writer records unchanged values as unchanged and never
overwrites a stored version.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select, update

from mia.config import Settings
from mia.db.models import IngestionRun
from mia.ingestion.base import FetchOptions, SourceAdapter, registry
from mia.ingestion.raw_store import RawStore
from mia.ingestion.runner import RunSummary, SessionFactory, run_live

log = logging.getLogger("mia.scheduler")

RunFn = Callable[[SourceAdapter, SessionFactory, RawStore, FetchOptions], Awaitable[RunSummary]]
Sleep = Callable[[float], Awaitable[None]]

INTERRUPTED = "interrupted: the process stopped before this run finished"
MAX_IDLE_SECONDS = 60.0


@dataclass
class ScheduleReport:
    runs: list[RunSummary] = field(default_factory=list)
    # Source code -> message, for a source whose job raised before it could record a run.
    errors: dict[str, str] = field(default_factory=dict)


def is_retryable(summary: RunSummary) -> bool:
    """Fetch and parse failures can be transient or fixed by a re-run. Conflicts cannot."""
    return summary.status == "failed" and summary.conflict_count == 0


def backoff_seconds(base: float, attempt: int) -> float:
    """Delay before retry number ``attempt + 1`` (attempt counts from 0)."""
    return base * (2**attempt)


def window_for(today: date, lookback_days: int) -> FetchOptions:
    return FetchOptions(start=today - timedelta(days=lookback_days), end=today)


def schedulable(adapter: SourceAdapter, options: FetchOptions) -> bool:
    """A source runs unattended only if it is available and, when it needs targets, has some.

    Manual CSV sources and SEC_8K cannot fetch without operator-supplied input, so a scheduled
    run could only fail; they are left to ``mia ingest``.
    """
    if adapter.requires_targets and not adapter.targets_for(options):
        return False
    return adapter.availability().available


async def recover_interrupted(
    sessions: SessionFactory, *, now: datetime, stale_after: timedelta
) -> int:
    """Close ``running`` ingestion rows older than ``stale_after``. Returns how many were closed."""
    async with sessions() as s:
        result = await s.execute(
            update(IngestionRun)
            .where(
                IngestionRun.status == "running",
                IngestionRun.started_at < now - stale_after,
            )
            .values(status="failed", finished_at=now, error_message=INTERRUPTED)
            .returning(IngestionRun.id)
        )
        closed = len(result.scalars().all())
        await s.commit()
    return closed


async def _source_busy(
    sessions: SessionFactory, source_code: str, *, now: datetime, stale_after: timedelta
) -> bool:
    async with sessions() as s:
        found = await s.scalar(
            select(IngestionRun.id)
            .where(
                IngestionRun.source_code == source_code,
                IngestionRun.status == "running",
                IngestionRun.started_at >= now - stale_after,
            )
            .limit(1)
        )
    return found is not None


async def run_source(
    adapter: SourceAdapter,
    *,
    sessions: SessionFactory,
    raw_store: RawStore,
    options: FetchOptions,
    now: datetime,
    retries: int,
    backoff: float,
    stale_after: timedelta,
    run: RunFn = run_live,
    sleep: Sleep = asyncio.sleep,
) -> RunSummary | None:
    """Run one source with retries. Returns None when the source was not run this cycle."""
    if not schedulable(adapter, options):
        log.info("source not scheduled (unavailable or no targets)", extra={"source": adapter.code})
        return None
    if await _source_busy(sessions, adapter.code, now=now, stale_after=stale_after):
        log.info("source already running, skipped", extra={"source": adapter.code})
        return None
    attempt = 0
    while True:
        summary = await run(adapter, sessions, raw_store, options)
        if not is_retryable(summary) or attempt >= retries:
            return summary
        delay = backoff_seconds(backoff, attempt)
        log.warning(
            "scheduled run failed, retrying",
            extra={
                "source": adapter.code,
                "attempt": attempt + 1,
                "delay_seconds": delay,
                "error": summary.error,
            },
        )
        await sleep(delay)
        attempt += 1


async def run_schedule(
    sessions: SessionFactory,
    settings: Settings,
    raw_store: RawStore,
    *,
    once: bool = False,
    stop: asyncio.Event | None = None,
    run: RunFn = run_live,
    sleep: Sleep = asyncio.sleep,
) -> ScheduleReport:
    """Run every available source now and then every interval, until ``stop`` is set.

    With ``once=True`` each source runs one time and the function returns.
    """
    stale_after = timedelta(minutes=settings.schedule_stale_after_minutes)
    closed = await recover_interrupted(sessions, now=datetime.now(UTC), stale_after=stale_after)
    if closed:
        log.warning("closed interrupted ingestion runs", extra={"count": closed})

    interval = settings.schedule_interval_hours * 3600
    loop = asyncio.get_running_loop()
    codes = sorted(registry.adapters)
    # Monotonic time at which each source is next due. All are due at start.
    due = dict.fromkeys(codes, 0.0)
    report = ScheduleReport()

    while True:
        for code in codes:
            if (stop is not None and stop.is_set()) or due[code] > loop.time():
                continue
            try:
                adapter = registry.get(code)(settings)
                summary = await run_source(
                    adapter,
                    sessions=sessions,
                    raw_store=raw_store,
                    options=window_for(datetime.now(UTC).date(), settings.schedule_lookback_days),
                    now=datetime.now(UTC),
                    retries=settings.schedule_retries,
                    backoff=settings.schedule_retry_backoff_seconds,
                    stale_after=stale_after,
                    run=run,
                    sleep=sleep,
                )
            except Exception as exc:  # one broken source must not stop the others
                log.exception("scheduled job raised", extra={"source": code})
                report.errors[code] = f"{type(exc).__name__}: {exc}"
            else:
                if summary is not None:
                    report.runs.append(summary)
            due[code] = loop.time() + interval

        if once or (stop is not None and stop.is_set()):
            return report
        idle = min(due.values()) - loop.time()
        await _idle(min(max(idle, 0.0), MAX_IDLE_SECONDS), stop, sleep)
        if stop is not None and stop.is_set():
            return report


async def _idle(seconds: float, stop: asyncio.Event | None, sleep: Sleep) -> None:
    if stop is None:
        await sleep(seconds)
        return
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass
