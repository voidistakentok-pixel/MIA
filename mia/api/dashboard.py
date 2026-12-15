"""Dashboard read model: status, bitemporal series, anomalies, reports, data quality, settings.

Every endpoint is a read. Values are never filled in or estimated: a missing source is reported
as missing, and credential fields report presence only, never the secret value.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import Select, func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url

from mia import __version__
from mia.api.explorer import Session, as_of_instant
from mia.db.models import (
    Asset,
    AutonomousRun,
    CorporateAction,
    DataQualityCheck,
    DataSourceRegistry,
    EconomicObservation,
    EconomicSeries,
    ForecastModel,
    IndexMembership,
    IngestionRun,
    MarketEvent,
    MarketPrice,
    ResearchHypothesis,
    ResearchReport,
)
from mia.research.autonomous.engine import ANOMALY_Z, CONTROL_CODE, MAX_LAG, STALE_DAYS, scan_series
from mia.research.data import load_economic_panel
from mia.research.discovery import MIN_ABS_R, MIN_OBS, Q_THRESHOLD, SPLIT, UNIVERSE

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

# Settings attribute names that hold a credential for each registered source.
_CREDENTIALS: dict[str, tuple[str, ...]] = {
    "ALPACA": ("alpaca_key_id", "alpaca_secret_key"),
    "BLS": ("bls_api_key",),
    "FRED": ("fred_api_key",),
    "SEC": ("contact_email",),
    "SEC_8K": ("contact_email",),
}

_COUNTED = {
    "economic_series": EconomicSeries,
    "economic_observations": EconomicObservation,
    "market_events": MarketEvent,
    "market_prices": MarketPrice,
    "corporate_actions": CorporateAction,
    "assets": Asset,
    "index_memberships": IndexMembership,
    "research_hypotheses": ResearchHypothesis,
    "autonomous_runs": AutonomousRun,
    "forecast_models": ForecastModel,
    "research_reports": ResearchReport,
}

# Capabilities the directive asks for that this build does not provide. Stated, never faked.
_BLOCKED = (
    {
        "area": "News intelligence",
        "detail": "No news provider is registered or licensed. No news is stored or scored.",
    },
    {
        "area": "Geopolitical risk",
        "detail": "No geopolitical event feed is registered. Only stored market events are shown.",
    },
    {
        "area": "Options",
        "detail": "No options chain provider is registered. No option prices or Greeks are stored.",
    },
    {
        "area": "Backtesting",
        "detail": "No trading backtest engine exists. Out-of-sample evidence is limited to "
        "forecast evaluations and hypothesis holdouts.",
    },
)


def _settings(request: Request):
    return request.app.state.settings


def _f(value: Any) -> float | None:
    return None if value is None else float(value)


def _iso(value: Any) -> str | None:
    return None if value is None else value.isoformat()


def _run_row(run: IngestionRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "source_code": run.source_code,
        "mode": run.mode,
        "status": run.status,
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "payload_count": run.payload_count,
        "parsed_count": run.parsed_count,
        "inserted_count": run.inserted_count,
        "unchanged_count": run.unchanged_count,
        "revision_count": run.revision_count,
        "conflict_count": run.conflict_count,
        "skipped": run.skipped,
        "error_message": run.error_message,
    }


def _credentials_present(settings: Any, source_code: str) -> bool | None:
    names = _CREDENTIALS.get(source_code)
    if names is None:
        return None
    if not names:
        return True
    return all(_has_secret(getattr(settings, name, None)) for name in names)


def _has_secret(value: Any) -> bool:
    if value is None:
        return False
    if hasattr(value, "get_secret_value"):
        return bool(value.get_secret_value())
    return bool(value)


async def _latest_runs(session: Session) -> dict[str, IngestionRun]:
    """Most recent ingestion run per source, by started_at."""
    rows = (
        (
            await session.execute(
                select(IngestionRun)
                .ext(postgresql.distinct_on(IngestionRun.source_code))
                .order_by(IngestionRun.source_code, IngestionRun.started_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {run.source_code: run for run in rows}


@router.get("/status")
async def status(request: Request, session: Session) -> dict[str, Any]:
    """Counts, source health, latest ingestion per source, and the list of capability gaps."""
    settings = _settings(request)
    counts = {}
    for name, model in _COUNTED.items():
        counts[name] = int(await session.scalar(select(func.count()).select_from(model)) or 0)

    sources = (
        (await session.execute(select(DataSourceRegistry).order_by(DataSourceRegistry.code)))
        .scalars()
        .all()
    )
    latest = await _latest_runs(session)
    source_rows = []
    for src in sources:
        run = latest.get(src.code)
        series_count = int(
            await session.scalar(
                select(func.count())
                .select_from(EconomicSeries)
                .where(EconomicSeries.source_code == src.code)
            )
            or 0
        )
        source_rows.append(
            {
                "code": src.code,
                "name": src.name,
                "integration_status": src.integration_status,
                "license_status": src.license_status,
                "series_count": series_count,
                "credentials_present": _credentials_present(settings, src.code),
                "last_run": _run_row(run) if run else None,
            }
        )

    since = datetime.now(UTC) - timedelta(days=7)
    checks = (
        await session.execute(
            select(DataQualityCheck.status, func.count())
            .where(DataQualityCheck.checked_at >= since)
            .group_by(DataQualityCheck.status)
        )
    ).all()
    hypotheses = (
        await session.execute(
            select(ResearchHypothesis.status, func.count()).group_by(ResearchHypothesis.status)
        )
    ).all()

    gaps: list[dict[str, str]] = []
    if counts["market_prices"] == 0:
        alpaca = _credentials_present(settings, "ALPACA")
        gaps.append(
            {
                "area": "Equity and ETF prices",
                "state": "no_data",
                "detail": "market_prices has no rows. ALPACA needs MIA_ALPACA_KEY_ID and "
                f"MIA_ALPACA_SECRET_KEY (configured: {'yes' if alpaca else 'no'}).",
            }
        )
    if counts["assets"] == 0:
        gaps.append(
            {
                "area": "Instrument master",
                "state": "no_data",
                "detail": "assets has no rows, so no listing can be priced or linked to a company.",
            }
        )
    if counts["index_memberships"] == 0:
        gaps.append(
            {
                "area": "Index membership",
                "state": "no_data",
                "detail": "index_memberships is empty. Load it with MANUAL_MEMBERSHIP.",
            }
        )
    if counts["corporate_actions"] == 0:
        gaps.append(
            {
                "area": "Corporate actions",
                "state": "no_data",
                "detail": "corporate_actions is empty. Splits and dividends are not known.",
            }
        )
    for run in latest.values():
        if run.status == "failed":
            gaps.append(
                {
                    "area": f"Ingestion: {run.source_code}",
                    "state": "failed",
                    "detail": run.error_message or "The latest run failed without a message.",
                }
            )
    gaps.extend({**item, "state": "blocked"} for item in _BLOCKED)

    return {
        "version": __version__,
        "app_env": settings.app_env,
        "generated_at": datetime.now(UTC).isoformat(),
        "counts": counts,
        "sources": source_rows,
        "quality_last_7_days": {status_: int(n) for status_, n in checks},
        "hypotheses_by_status": {status_: int(n) for status_, n in hypotheses},
        "gaps": gaps,
    }


@router.get("/series")
async def list_series(
    session: Session,
    source: Annotated[str | None, Query(max_length=64)] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
) -> dict[str, Any]:
    """Every stored economic series with its coverage and latest known observation."""
    stmt: Select = (
        select(
            EconomicSeries.code,
            EconomicSeries.name,
            EconomicSeries.source_code,
            EconomicSeries.unit,
            EconomicSeries.frequency,
            EconomicSeries.availability_rule,
            EconomicSeries.lag_days,
            func.count(EconomicObservation.id).label("observations"),
            func.min(EconomicObservation.obs_date).label("first_obs_date"),
            func.max(EconomicObservation.obs_date).label("last_obs_date"),
            func.max(EconomicObservation.first_available).label("last_known_at"),
        )
        .outerjoin(EconomicObservation, EconomicObservation.series_id == EconomicSeries.id)
        .group_by(EconomicSeries.id)
        .order_by(EconomicSeries.source_code, EconomicSeries.code)
    )
    if source:
        stmt = stmt.where(EconomicSeries.source_code == source)
    if q:
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(EconomicSeries.code.ilike(pattern) | EconomicSeries.name.ilike(pattern))
    rows = (await session.execute(stmt)).mappings().all()
    return {
        "count": len(rows),
        "series": [
            {
                **{k: row[k] for k in ("code", "name", "source_code", "unit", "frequency")},
                "availability_rule": row["availability_rule"],
                "lag_days": row["lag_days"],
                "observations": int(row["observations"]),
                "first_obs_date": _iso(row["first_obs_date"]),
                "last_obs_date": _iso(row["last_obs_date"]),
                "last_known_at": _iso(row["last_known_at"]),
            }
            for row in rows
        ],
    }


@router.get("/series/{code}")
async def series_detail(
    code: str,
    session: Session,
    as_of: Annotated[str | None, Query(description="ISO 8601 instant; default now")] = None,
    start: date | None = None,
    end: date | None = None,
    limit: Annotated[int, Query(ge=1, le=50000)] = 5000,
) -> dict[str, Any]:
    """Observations as they were known at ``as_of``: one value per obs_date, the newest version
    whose ``first_available`` is at or before ``as_of``."""
    series = (
        await session.execute(select(EconomicSeries).where(EconomicSeries.code == code))
    ).scalar_one_or_none()
    if series is None:
        raise HTTPException(404, f"series not found: {code}")
    instant = as_of_instant(as_of)
    if start and end and start > end:
        raise HTTPException(422, "start is after end")

    base = [
        EconomicObservation.series_id == series.id,
        EconomicObservation.first_available <= instant,
    ]
    if start:
        base.append(EconomicObservation.obs_date >= start)
    if end:
        base.append(EconomicObservation.obs_date <= end)

    latest_rows = (
        await session.execute(
            select(
                EconomicObservation.obs_date,
                EconomicObservation.value,
                EconomicObservation.first_available,
                EconomicObservation.vintage,
                EconomicObservation.revision_observed,
            )
            .where(*base)
            .ext(postgresql.distinct_on(EconomicObservation.obs_date))
            .order_by(
                EconomicObservation.obs_date,
                EconomicObservation.first_available.desc(),
                EconomicObservation.ingested_at.desc(),
            )
        )
    ).all()

    revised = int(
        await session.scalar(
            select(func.count()).select_from(
                select(EconomicObservation.obs_date)
                .where(*base)
                .group_by(EconomicObservation.obs_date)
                .having(func.count() > 1)
                .subquery()
            )
        )
        or 0
    )

    total = len(latest_rows)
    tail = latest_rows[-limit:]
    return {
        "series": {
            "code": series.code,
            "name": series.name,
            "source_code": series.source_code,
            "unit": series.unit,
            "frequency": series.frequency,
            "availability_rule": series.availability_rule,
            "lag_days": series.lag_days,
            "description": series.description,
        },
        "as_of": instant.isoformat(),
        "total_points": total,
        "returned_points": len(tail),
        "truncated": total > len(tail),
        "revised_points": revised,
        "points": [
            {
                "obs_date": row.obs_date.isoformat(),
                "value": _f(row.value),
                "first_available": row.first_available.isoformat(),
                "vintage": _iso(row.vintage),
                "revised": bool(row.revision_observed),
            }
            for row in tail
        ],
    }


@router.get("/anomalies")
async def anomalies(
    request: Request,
    session: Session,
    as_of: Annotated[str | None, Query(description="ISO 8601 instant; default now")] = None,
) -> dict[str, Any]:
    """Latest-vintage robust z-score and staleness for the engine's fixed series universe.

    Uses the same scan as the autonomous engine, so flags here match those in a run.
    """
    instant = as_of_instant(as_of)
    codes = [code for code, _ in UNIVERSE]
    panel = await load_economic_panel(session, codes, mode="point_in_time", as_of=instant)
    thresholds = {"anomaly_z": ANOMALY_Z, "stale_days": STALE_DAYS, "min_observations": MIN_OBS}
    if panel.frame.is_empty():
        return {
            "as_of": instant.isoformat(),
            "panel_end": None,
            "flagged": 0,
            "rows": [],
            "thresholds": thresholds,
        }
    rows = scan_series(panel.frame)
    return {
        "as_of": instant.isoformat(),
        "panel_end": _iso(panel.frame["obs_date"].max()),
        "flagged": sum(1 for row in rows if row.get("flagged")),
        "rows": rows,
        "thresholds": thresholds,
    }


@router.get("/reports")
async def list_reports(
    session: Session,
    kind: Annotated[str | None, Query(max_length=24)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    stmt = select(ResearchReport).order_by(ResearchReport.created_at.desc()).limit(limit)
    if kind:
        stmt = stmt.where(ResearchReport.kind == kind)
    reports = (await session.execute(stmt)).scalars().all()
    return {
        "count": len(reports),
        "reports": [
            {
                "id": str(r.id),
                "kind": r.kind,
                "run_id": str(r.run_id) if r.run_id else None,
                "title": r.title,
                "answer": r.answer,
                "created_at": _iso(r.created_at),
            }
            for r in reports
        ],
    }


@router.get("/reports/{report_id}")
async def report_detail(report_id: uuid.UUID, session: Session) -> dict[str, Any]:
    report = await session.get(ResearchReport, report_id)
    if report is None:
        raise HTTPException(404, "report not found")
    return {
        "id": str(report.id),
        "kind": report.kind,
        "run_id": str(report.run_id) if report.run_id else None,
        "title": report.title,
        "answer": report.answer,
        "body": report.body,
        "created_at": _iso(report.created_at),
    }


@router.get("/data-quality")
async def data_quality(
    session: Session,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    """Check outcomes by name over a window, the most recent non-passing checks, and recent runs."""
    since = datetime.now(UTC) - timedelta(days=days)
    by_check = (
        await session.execute(
            select(DataQualityCheck.check_name, DataQualityCheck.status, func.count())
            .where(DataQualityCheck.checked_at >= since)
            .group_by(DataQualityCheck.check_name, DataQualityCheck.status)
            .order_by(DataQualityCheck.check_name, DataQualityCheck.status)
        )
    ).all()
    issues = (
        await session.execute(
            select(
                DataQualityCheck.checked_at,
                DataQualityCheck.check_name,
                DataQualityCheck.status,
                DataQualityCheck.detail,
                EconomicSeries.code.label("series_code"),
                DataQualityCheck.run_id,
            )
            .outerjoin(EconomicSeries, EconomicSeries.id == DataQualityCheck.series_id)
            .where(DataQualityCheck.checked_at >= since, DataQualityCheck.status != "pass")
            .order_by(DataQualityCheck.checked_at.desc())
            .limit(limit)
        )
    ).all()
    runs = (
        (
            await session.execute(
                select(IngestionRun).order_by(IngestionRun.started_at.desc()).limit(50)
            )
        )
        .scalars()
        .all()
    )
    return {
        "window_days": days,
        "by_check": [{"check": name, "status": st, "count": int(n)} for name, st, n in by_check],
        "issues": [
            {
                "checked_at": _iso(row.checked_at),
                "check": row.check_name,
                "status": row.status,
                "series_code": row.series_code,
                "run_id": str(row.run_id) if row.run_id else None,
                "detail": row.detail,
            }
            for row in issues
        ],
        "runs": [_run_row(run) for run in runs],
    }


@router.get("/settings")
async def settings_view(request: Request, session: Session) -> dict[str, Any]:
    """Effective configuration with secrets reduced to presence flags."""
    settings = _settings(request)
    url = make_url(settings.database_url)
    sources = (
        (await session.execute(select(DataSourceRegistry).order_by(DataSourceRegistry.code)))
        .scalars()
        .all()
    )
    return {
        "app": {"name": "Market Intelligence AI", "version": __version__, "env": settings.app_env},
        "database": {
            "host": url.host,
            "port": url.port,
            "database": url.database,
            "user": url.username,
            "password": "set" if url.password else "not set",
        },
        "data_dir": str(settings.data_dir),
        "logging": {"level": settings.log_level, "json": settings.log_json},
        "credentials": {
            "fred_api_key": _has_secret(settings.fred_api_key),
            "bls_api_key": _has_secret(settings.bls_api_key),
            "alpaca_key_id": _has_secret(settings.alpaca_key_id),
            "alpaca_secret_key": _has_secret(settings.alpaca_secret_key),
            "nasdaq_data_link_api_key": _has_secret(settings.nasdaq_data_link_api_key),
            "contact_email": bool(settings.contact_email),
        },
        "providers": [
            {
                "code": src.code,
                "name": src.name,
                "integration_status": src.integration_status,
                "license_status": src.license_status,
                "credentials_present": _credentials_present(settings, src.code),
                "base_url": src.base_url,
            }
            for src in sources
        ],
        "research_parameters": {
            "min_observations": MIN_OBS,
            "q_threshold": Q_THRESHOLD,
            "min_abs_correlation": MIN_ABS_R,
            "split_fraction": SPLIT,
            "max_lag_days": MAX_LAG,
            "anomaly_z": ANOMALY_Z,
            "stale_days": STALE_DAYS,
            "control_series": CONTROL_CODE,
        },
        "notes": [
            "Credentials are shown as presence flags only; values are never returned.",
            "Set MIA_CONTACT_EMAIL before using SEC endpoints; SEC requires a declared contact.",
            "Agents run deterministically without an LLM key; no model output is generated.",
        ],
    }
