"""Runs an adapter end to end and records every step in the database.

Live run: fetch -> store raw payloads (content-addressed, verified) -> parse -> write -> checks.
Replay:   read stored payloads for a finished live run -> parse -> write. No network access.

Each run row is written before any work starts, so a crash leaves a visible ``running`` row
rather than silent progress. Replays use the original run's start time as ``ingested_at``, so
``first_seen`` times and the stored observations reproduce exactly.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mia.db.models import IngestionRun, IngestionRunPayload, RawPayload
from mia.ingestion.base import FetchOptions, SourceAdapter
from mia.ingestion.event_writer import write_events
from mia.ingestion.http import IngestionError
from mia.ingestion.market_writer import write_market
from mia.ingestion.quality import compute_checks, save_checks
from mia.ingestion.raw_store import RawStore
from mia.ingestion.types import FetchedPayload, ParseContext, ParseResult, StoredPayload
from mia.ingestion.writer import upsert_series, write_observations

log = logging.getLogger(__name__)

SessionFactory = async_sessionmaker[AsyncSession]


@dataclass
class RunSummary:
    run_id: uuid.UUID
    source_code: str
    mode: str
    status: str
    payload_count: int = 0
    parsed_count: int = 0
    inserted_count: int = 0
    unchanged_count: int = 0
    revision_count: int = 0
    conflict_count: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    failed_checks: list[str] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["run_id"] = str(self.run_id)
        return out


def _now() -> datetime:
    return datetime.now(UTC)


async def _create_run(
    sessions: SessionFactory,
    *,
    source_code: str,
    mode: str,
    options: dict[str, Any],
    started_at: datetime,
    run_id: uuid.UUID | None = None,
    replay_of_id: uuid.UUID | None = None,
    status: str = "running",
) -> uuid.UUID:
    run_id = run_id or uuid.uuid4()
    async with sessions() as s:
        s.add(
            IngestionRun(
                id=run_id,
                source_code=source_code,
                mode=mode,
                status=status,
                started_at=started_at,
                replay_of_id=replay_of_id,
                options=options,
            )
        )
        await s.commit()
    return run_id


async def _close_run(
    sessions: SessionFactory,
    run_id: uuid.UUID,
    *,
    status: str,
    error: str | None = None,
    summary: ParseResult | None = None,
    stats: Any = None,
    payload_count: int | None = None,
) -> RunSummary:
    async with sessions() as s:
        run = await s.get(IngestionRun, run_id)
        assert run is not None
        run.status = status
        run.finished_at = _now()
        run.error_message = error
        if payload_count is not None:
            run.payload_count = payload_count
        if summary is not None:
            run.parsed_count = summary.row_count
            run.skipped = dict(summary.skipped)
        if stats is not None:
            run.inserted_count = stats.inserted
            run.unchanged_count = stats.unchanged
            run.revision_count = stats.revisions
            run.conflict_count = stats.conflicts
        await s.commit()
        failed = await _failed_check_names(s, run_id)
        return RunSummary(
            run_id=run_id,
            source_code=run.source_code,
            mode=run.mode,
            status=status,
            payload_count=run.payload_count,
            parsed_count=run.parsed_count,
            inserted_count=run.inserted_count,
            unchanged_count=run.unchanged_count,
            revision_count=run.revision_count,
            conflict_count=run.conflict_count,
            skipped=dict(run.skipped or {}),
            failed_checks=failed,
            error=error,
        )


async def _failed_check_names(s: AsyncSession, run_id: uuid.UUID) -> list[str]:
    from mia.db.models import DataQualityCheck

    rows = await s.execute(
        select(DataQualityCheck.check_name).where(
            DataQualityCheck.run_id == run_id, DataQualityCheck.status == "fail"
        )
    )
    return sorted({r[0] for r in rows.all()})


async def _store_payloads(
    sessions: SessionFactory,
    raw_store: RawStore,
    source_code: str,
    run_id: uuid.UUID,
    fetched: list[FetchedPayload],
    fetched_at: datetime,
) -> list[StoredPayload]:
    stored: list[StoredPayload] = []
    async with sessions() as s:
        for seq, fp in enumerate(fetched):
            put = raw_store.put(source_code, fp.body)
            await s.execute(
                pg_insert(RawPayload)
                .values(
                    id=uuid.uuid4(),
                    source_code=source_code,
                    sha256=put.sha256,
                    url=fp.url,
                    content_type=fp.content_type,
                    byte_size=put.byte_size,
                    storage_path=str(put.path),
                    fetched_at=fetched_at,
                )
                .on_conflict_do_nothing(constraint="uq_raw_payloads_content")
            )
            payload_id = (
                await s.execute(
                    select(RawPayload.id).where(
                        RawPayload.source_code == source_code,
                        RawPayload.sha256 == put.sha256,
                    )
                )
            ).scalar_one()
            await s.execute(
                pg_insert(IngestionRunPayload).values(
                    run_id=run_id, seq=seq, payload_id=payload_id, meta=fp.meta
                )
            )
            stored.append(
                StoredPayload(
                    sha256=put.sha256,
                    url=fp.url,
                    content_type=fp.content_type,
                    body=fp.body,
                    meta=fp.meta,
                )
            )
        await s.commit()
    return stored


async def _parse_and_write(
    adapter: SourceAdapter,
    sessions: SessionFactory,
    run_id: uuid.UUID,
    payloads: list[StoredPayload],
    *,
    ingested_at: datetime,
    end: date,
) -> RunSummary:
    try:
        parsed = adapter.parse(payloads, ParseContext(ingested_at=ingested_at))
        async with sessions() as s:
            series_ids = await upsert_series(s, parsed.series)
            stats = await write_observations(
                s,
                parsed.observations,
                series_ids=series_ids,
                run_id=run_id,
                ingested_at=ingested_at,
            )
            await write_market(
                s,
                parsed,
                source_code=adapter.code,
                run_id=run_id,
                ingested_at=ingested_at,
                stats=stats,
            )
            await write_events(
                s,
                parsed,
                source_code=adapter.code,
                run_id=run_id,
                ingested_at=ingested_at,
                stats=stats,
            )
            checks = await compute_checks(
                s,
                series=parsed.series,
                series_ids=series_ids,
                stats=stats,
                skipped=parsed.skipped,
                end=end,
            )
            await save_checks(s, run_id, checks, series_ids)
            await s.commit()
    except Exception as exc:  # the run row must record the failure, whatever it was
        log.exception("parse/write failed", extra={"source": adapter.code, "run_id": str(run_id)})
        return await _close_run(
            sessions,
            run_id,
            status="failed",
            error=f"{type(exc).__name__}: {exc}",
            payload_count=len(payloads),
        )
    status = "failed" if stats.conflicts else "succeeded"
    return await _close_run(
        sessions,
        run_id,
        status=status,
        error=(
            f"{stats.conflicts} write conflict(s); see data_quality_checks"
            if stats.conflicts
            else None
        ),
        summary=parsed,
        stats=stats,
        payload_count=len(payloads),
    )


async def run_live(
    adapter: SourceAdapter,
    sessions: SessionFactory,
    raw_store: RawStore,
    options: FetchOptions,
) -> RunSummary:
    started = _now()
    targets = list(adapter.targets_for(options))
    run_options = {
        "start": options.start.isoformat(),
        "end": options.end.isoformat(),
        "targets": targets,
    }
    run_id = await _create_run(
        sessions, source_code=adapter.code, mode="live", options=run_options, started_at=started
    )

    availability = adapter.availability()
    if not availability.available:
        return await _close_run(
            sessions, run_id, status="skipped", error=availability.reason, payload_count=0
        )

    try:
        async with adapter.make_fetcher() as http:
            fetched = await adapter.fetch(
                http, FetchOptions(options.start, options.end, tuple(targets))
            )
        if not fetched:
            raise IngestionError("source returned no payloads")
        stored = await _store_payloads(sessions, raw_store, adapter.code, run_id, fetched, _now())
    except Exception as exc:
        log.warning("fetch failed", extra={"source": adapter.code, "error": str(exc)})
        return await _close_run(
            sessions,
            run_id,
            status="failed",
            error=f"fetch: {type(exc).__name__}: {exc}",
            payload_count=0,
        )

    return await _parse_and_write(
        adapter, sessions, run_id, stored, ingested_at=started, end=options.end
    )


async def run_replay(
    adapter_for: Any,
    sessions: SessionFactory,
    raw_store: RawStore,
    source_run_id: uuid.UUID,
) -> RunSummary:
    """Re-parse the raw payloads of a finished live run. ``adapter_for`` maps a source code to an
    adapter instance, so the caller controls settings."""
    async with sessions() as s:
        original = await s.get(IngestionRun, source_run_id)
        if original is None:
            raise IngestionError(f"no such run: {source_run_id}")
        if original.mode != "live" or original.status not in ("succeeded", "failed"):
            raise IngestionError("only finished live runs can be replayed")
        rows = (
            await s.execute(
                select(
                    RawPayload.sha256,
                    RawPayload.url,
                    RawPayload.content_type,
                    IngestionRunPayload.meta,
                )
                .join(RawPayload, RawPayload.id == IngestionRunPayload.payload_id)
                .where(IngestionRunPayload.run_id == source_run_id)
                .order_by(IngestionRunPayload.seq)
            )
        ).all()
        source_code = original.source_code
        ingested_at = original.started_at
        end = date.fromisoformat(original.options["end"])
        options = dict(original.options)

    if not rows:
        raise IngestionError("run stored no raw payloads; nothing to replay")

    payloads = [
        StoredPayload(
            sha256=sha,
            url=url,
            content_type=ctype,
            body=raw_store.read(source_code, sha),
            meta=dict(meta or {}),
        )
        for sha, url, ctype, meta in rows
    ]
    adapter = adapter_for(source_code)
    replay_id = await _create_run(
        sessions,
        source_code=source_code,
        mode="replay",
        options=options,
        started_at=_now(),
        replay_of_id=source_run_id,
    )
    return await _parse_and_write(
        adapter, sessions, replay_id, payloads, ingested_at=ingested_at, end=end
    )
