"""Research outputs: stored runs, their relationships and regimes, and the full run record.

Read-only. A run is created by ``mia research run``; the API reports what a run produced and
never triggers one. Each relationship is an association between two series, never a strategy.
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
from mia.db.models import AssetRelationship, MarketRegime

router = APIRouter(prefix="/api/research", tags=["research"])

Session = Annotated[AsyncSession, Depends(get_session)]
Limit = Annotated[int, Query(ge=1, le=200)]
MAX_ROWS = 5_000


def _settings(request: Request) -> Settings:
    return request.app.state.settings


@router.get("/runs")
async def list_runs(session: Session, limit: Limit = 20) -> list[dict[str, Any]]:
    """Runs newest first, identified by the relationship rows they wrote."""
    query = (
        select(
            AssetRelationship.run_id,
            func.min(AssetRelationship.created_at).label("created_at"),
            func.count().label("relationship_rows"),
        )
        .group_by(AssetRelationship.run_id)
        .order_by(func.min(AssetRelationship.created_at).desc())
        .limit(limit)
    )
    rows = (await session.execute(query)).all()
    return [
        {
            "run_id": str(r.run_id),
            "created_at": r.created_at.isoformat(),
            "relationship_rows": r.relationship_rows,
        }
        for r in rows
    ]


@router.get("/runs/{run_id}")
async def run_record(run_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """The full run record, including blocked analyses and their reasons."""
    path = _settings(request).data_dir / "research" / f"{run_id}.json"
    if not path.is_file():
        raise HTTPException(404, "no run record for this run_id")
    return json.loads(path.read_text(encoding="utf-8"))


@router.get("/runs/{run_id}/relationships")
async def relationships(
    run_id: uuid.UUID,
    session: Session,
    kind: Annotated[str | None, Query(pattern="^(pair|discovery)$")] = None,
) -> list[dict[str, Any]]:
    query = select(AssetRelationship).where(AssetRelationship.run_id == run_id)
    if kind:
        query = query.where(AssetRelationship.relation_kind == kind)
    query = query.order_by(AssetRelationship.relation_key).limit(MAX_ROWS + 1)
    rows = (await session.execute(query)).scalars().all()
    if len(rows) > MAX_ROWS:
        raise HTTPException(422, f"more than {MAX_ROWS} rows; filter by kind")
    return [
        {
            "relation_kind": r.relation_kind,
            "relation_key": r.relation_key,
            "left_code": r.left_code,
            "right_code": r.right_code,
            "lag_days": r.lag_days,
            "status": r.status,
            "verdict": r.verdict,
            "obs_count": r.obs_count,
            "window_start": r.window_start.isoformat() if r.window_start else None,
            "window_end": r.window_end.isoformat() if r.window_end else None,
            "correlation": float(r.correlation) if r.correlation is not None else None,
            "p_value": r.p_value,
            "q_value": r.q_value,
            "payload": r.payload,
        }
        for r in rows
    ]


@router.get("/runs/{run_id}/regimes")
async def regimes(
    run_id: uuid.UUID, session: Session, model: str | None = None
) -> list[dict[str, Any]]:
    query = select(MarketRegime).where(MarketRegime.run_id == run_id)
    if model:
        query = query.where(MarketRegime.model_code == model)
    query = query.order_by(MarketRegime.model_code, MarketRegime.obs_date).limit(MAX_ROWS + 1)
    rows = (await session.execute(query)).scalars().all()
    if len(rows) > MAX_ROWS:
        raise HTTPException(422, f"more than {MAX_ROWS} rows; filter by model")
    return [
        {
            "model_code": r.model_code,
            "obs_date": r.obs_date.isoformat(),
            "label": r.label,
            "probability": r.probability,
            "features": r.features,
        }
        for r in rows
    ]
