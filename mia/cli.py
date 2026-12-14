"""Command-line entry point: ``mia sources``, ``mia ingest``, ``mia replay``, ``mia runs``,
``mia research``, ``mia forecast``.

Every command prints JSON to stdout so results can be piped into other tools.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import mia.ingestion.sources  # noqa: F401  (registers every adapter)
from mia.config import Settings, get_settings
from mia.db.models import AssetRelationship, DataSourceRegistry, ForecastModel, IngestionRun
from mia.db.session import create_engine, create_session_factory
from mia.forecasting.runner import run_forecasting
from mia.ingestion.base import FetchOptions, SourceAdapter, registry
from mia.ingestion.raw_store import RawStore
from mia.ingestion.runner import run_live, run_replay
from mia.research.runner import run_research


def _raw_store(settings: Settings) -> RawStore:
    return RawStore(settings.data_dir / "raw")


def _adapter(code: str, settings: Settings) -> SourceAdapter:
    return registry.get(code)(settings)


def _emit(obj: Any) -> None:
    json.dump(obj, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


async def _sync_registry(sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    """Make ``data_source_registry`` match the adapters in code."""
    async with sessions() as s:
        for code in sorted(registry.adapters):
            adapter = _adapter(code, settings)
            values = {
                "code": code,
                "name": adapter.name,
                "base_url": adapter.base_url,
                "license_status": adapter.license_status,
                "license_notes": adapter.license_notes,
                "integration_status": "implemented",
            }
            stmt = pg_insert(DataSourceRegistry).values(id=uuid.uuid4(), **values)
            stmt = stmt.on_conflict_do_update(
                index_elements=[DataSourceRegistry.code],
                set_={k: v for k, v in values.items() if k != "code"},
            )
            await s.execute(stmt)
        await s.commit()


async def _cmd_sources(settings: Settings, engine: AsyncEngine, args: argparse.Namespace) -> None:
    sessions = create_session_factory(engine)
    await _sync_registry(sessions, settings)
    rows = []
    for code in sorted(registry.adapters):
        adapter = _adapter(code, settings)
        avail = adapter.availability()
        rows.append(
            {
                "code": code,
                "name": adapter.name,
                "available": avail.available,
                "reason": avail.reason,
                "license_status": adapter.license_status,
                "default_targets": list(adapter.default_targets),
            }
        )
    _emit(rows)


async def _cmd_ingest(settings: Settings, engine: AsyncEngine, args: argparse.Namespace) -> None:
    sessions = create_session_factory(engine)
    await _sync_registry(sessions, settings)
    adapter = _adapter(args.source, settings)
    options = FetchOptions(
        start=args.start,
        end=args.end,
        targets=tuple(t.strip() for t in args.targets.split(",") if t.strip())
        if args.targets
        else (),
    )
    summary = await run_live(adapter, sessions, _raw_store(settings), options)
    _emit(summary.to_dict())
    if summary.status == "failed":
        raise SystemExit(1)


async def _cmd_replay(settings: Settings, engine: AsyncEngine, args: argparse.Namespace) -> None:
    sessions = create_session_factory(engine)
    summary = await run_replay(
        lambda code: _adapter(code, settings),
        sessions,
        _raw_store(settings),
        uuid.UUID(args.run_id),
    )
    _emit(summary.to_dict())
    if summary.status == "failed":
        raise SystemExit(1)


async def _cmd_runs(settings: Settings, engine: AsyncEngine, args: argparse.Namespace) -> None:
    sessions = create_session_factory(engine)
    async with sessions() as s:
        query = select(IngestionRun).order_by(IngestionRun.started_at.desc()).limit(args.limit)
        if args.source:
            query = query.where(IngestionRun.source_code == args.source)
        runs = (await s.execute(query)).scalars().all()
    _emit(
        [
            {
                "run_id": str(r.id),
                "source": r.source_code,
                "mode": r.mode,
                "status": r.status,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "payloads": r.payload_count,
                "parsed": r.parsed_count,
                "inserted": r.inserted_count,
                "unchanged": r.unchanged_count,
                "revisions": r.revision_count,
                "conflicts": r.conflict_count,
                "error": r.error_message,
            }
            for r in runs
        ]
    )


async def _cmd_forecast(settings: Settings, engine: AsyncEngine, args: argparse.Namespace) -> None:
    sessions = create_session_factory(engine)
    if args.action == "run":
        _emit(await run_forecasting(sessions, settings))
        return
    async with sessions() as s:
        query = (
            select(
                ForecastModel.run_id,
                func.min(ForecastModel.created_at).label("created_at"),
                func.count().label("rows"),
            )
            .group_by(ForecastModel.run_id)
            .order_by(func.min(ForecastModel.created_at).desc())
            .limit(args.limit)
        )
        runs = (await s.execute(query)).all()
    _emit(
        [
            {"run_id": str(r.run_id), "created_at": r.created_at, "candidate_rows": r.rows}
            for r in runs
        ]
    )


async def _cmd_research(settings: Settings, engine: AsyncEngine, args: argparse.Namespace) -> None:
    sessions = create_session_factory(engine)
    if args.action == "run":
        record = await run_research(sessions, settings)
        _emit(record)
        return
    async with sessions() as s:
        query = (
            select(
                AssetRelationship.run_id,
                func.min(AssetRelationship.created_at).label("created_at"),
                func.count().label("rows"),
            )
            .group_by(AssetRelationship.run_id)
            .order_by(func.min(AssetRelationship.created_at).desc())
            .limit(args.limit)
        )
        runs = (await s.execute(query)).all()
    _emit(
        [
            {"run_id": str(r.run_id), "created_at": r.created_at, "relationship_rows": r.rows}
            for r in runs
        ]
    )


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {text!r}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mia", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("sources", help="list source adapters, credentials and licence status")

    ingest = sub.add_parser("ingest", help="fetch, store and parse one source")
    ingest.add_argument("source", choices=sorted(registry.adapters))
    today = datetime.now(UTC).date()
    ingest.add_argument("--start", type=_date, default=today - timedelta(days=365))
    ingest.add_argument("--end", type=_date, default=today)
    ingest.add_argument("--targets", default="", help="comma-separated series, markets or symbols")

    replay = sub.add_parser("replay", help="re-parse stored raw payloads of a finished run")
    replay.add_argument("run_id")

    runs = sub.add_parser("runs", help="list recent ingestion runs")
    runs.add_argument("--source", default=None)
    runs.add_argument("--limit", type=int, default=20)

    research = sub.add_parser("research", help="run the research laboratory or list its runs")
    research.add_argument("action", choices=["run", "list"])
    research.add_argument("--limit", type=int, default=20)

    forecast = sub.add_parser("forecast", help="run the forecasting laboratory or list its runs")
    forecast.add_argument("action", choices=["run", "list"])
    forecast.add_argument("--limit", type=int, default=20)
    return parser


_COMMANDS = {
    "sources": _cmd_sources,
    "ingest": _cmd_ingest,
    "replay": _cmd_replay,
    "runs": _cmd_runs,
    "research": _cmd_research,
    "forecast": _cmd_forecast,
}


async def _main_async(argv: list[str] | None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    engine = create_engine(settings)
    try:
        await _COMMANDS[args.command](settings, engine, args)
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> None:
    try:
        code = asyncio.run(_main_async(argv))
    except SystemExit:
        raise
    except Exception as exc:  # report operational errors without a traceback
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    raise SystemExit(code)


if __name__ == "__main__":
    main()
