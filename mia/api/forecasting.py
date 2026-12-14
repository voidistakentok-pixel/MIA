"""Forecasting laboratory outputs: stored runs, candidate gates, scores and forecasts.

Read-only. A run is created by ``mia forecast run``; the API reports what a run produced and
never triggers one. Every forecast here is research output, not a trading signal.
"""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from mia.api.explorer import get_session
from mia.config import Settings
from mia.db.models import Forecast, ForecastEvaluation, ForecastModel

router = APIRouter(prefix="/api/forecasting", tags=["forecasting"])

Session = Annotated[AsyncSession, Depends(get_session)]
Limit = Annotated[int, Query(ge=1, le=200)]
MAX_ROWS = 5_000


def _settings(request: Request) -> Settings:
    return request.app.state.settings


@router.get("/runs")
async def list_runs(session: Session, limit: Limit = 20) -> list[dict[str, Any]]:
    """Runs newest first, identified by the candidate rows they wrote."""
    query = (
        select(
            ForecastModel.run_id,
            func.min(ForecastModel.created_at).label("created_at"),
            func.count().label("candidate_rows"),
        )
        .group_by(ForecastModel.run_id)
        .order_by(func.min(ForecastModel.created_at).desc())
        .limit(limit)
    )
    rows = (await session.execute(query)).all()
    return [
        {
            "run_id": str(r.run_id),
            "created_at": r.created_at.isoformat(),
            "candidate_rows": r.candidate_rows,
        }
        for r in rows
    ]


@router.get("/runs/{run_id}")
async def run_record(run_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """The full run record: gates, multiple-testing family, provenance and every target."""
    path = _settings(request).data_dir / "research" / f"forecast_{run_id}.json"
    if not path.is_file():
        raise HTTPException(404, "no forecast record for this run_id")
    return json.loads(path.read_text(encoding="utf-8"))


@router.get("/runs/{run_id}/models")
async def candidates(
    run_id: uuid.UUID,
    session: Session,
    target: str | None = None,
    status: Annotated[
        str | None, Query(pattern="^(passed|failed|benchmark|not_evaluated)$")
    ] = None,
) -> list[dict[str, Any]]:
    query = select(ForecastModel).where(ForecastModel.run_id == run_id)
    if target:
        query = query.where(ForecastModel.target_code == target)
    if status:
        query = query.where(ForecastModel.status == status)
    query = query.order_by(ForecastModel.target_code, ForecastModel.model_code).limit(MAX_ROWS + 1)
    rows = (await session.execute(query)).scalars().all()
    if len(rows) > MAX_ROWS:
        raise HTTPException(422, f"more than {MAX_ROWS} rows; filter by target")
    return [
        {
            "target_code": r.target_code,
            "model_code": r.model_code,
            "kind": r.kind,
            "is_benchmark": r.is_benchmark,
            "status": r.status,
            "description": r.description,
            "payload": r.payload,
        }
        for r in rows
    ]


@router.get("/runs/{run_id}/evaluations")
async def evaluations(
    run_id: uuid.UUID,
    session: Session,
    target: str | None = None,
    model: str | None = None,
    split: Annotated[str | None, Query(pattern="^(development|holdout|full)$")] = None,
) -> list[dict[str, Any]]:
    query = select(ForecastEvaluation).where(ForecastEvaluation.run_id == run_id)
    if target:
        query = query.where(ForecastEvaluation.target_code == target)
    if model:
        query = query.where(ForecastEvaluation.model_code == model)
    if split:
        query = query.where(ForecastEvaluation.split == split)
    query = query.order_by(
        ForecastEvaluation.target_code, ForecastEvaluation.model_code, ForecastEvaluation.split
    ).limit(MAX_ROWS + 1)
    rows = (await session.execute(query)).scalars().all()
    if len(rows) > MAX_ROWS:
        raise HTTPException(422, f"more than {MAX_ROWS} rows; filter by target or model")
    return [
        {
            "target_code": r.target_code,
            "model_code": r.model_code,
            "split": r.split,
            "n": r.n,
            "mse": r.mse,
            "mae": r.mae,
            "benchmark_mse": r.benchmark_mse,
            "skill": r.skill,
            "dm_stat": r.dm_stat,
            "dm_p": r.dm_p,
            "q_value": r.q_value,
            "hit_rate": r.hit_rate,
            "coverage": r.coverage,
            "interval_width": r.interval_width,
            "payload": r.payload,
        }
        for r in rows
    ]


@router.get("/runs/{run_id}/forecasts")
async def forecasts(
    run_id: uuid.UUID,
    session: Session,
    target: str,
    model: str,
    split: Annotated[str | None, Query(pattern="^(development|holdout)$")] = None,
) -> list[dict[str, Any]]:
    query = select(Forecast).where(
        Forecast.run_id == run_id, Forecast.target_code == target, Forecast.model_code == model
    )
    if split:
        query = query.where(Forecast.split == split)
    query = query.order_by(Forecast.obs_date).limit(MAX_ROWS + 1)
    rows = (await session.execute(query)).scalars().all()
    if len(rows) > MAX_ROWS:
        raise HTTPException(422, f"more than {MAX_ROWS} rows; filter by split")
    return [
        {
            "split": r.split,
            "origin_date": r.origin_date.isoformat(),
            "obs_date": r.obs_date.isoformat(),
            "prediction": r.prediction,
            "lower": r.lower,
            "upper": r.upper,
            "realised": r.realised,
        }
        for r in rows
    ]
