"""Autonomous research: runs, hypotheses and their status history, experiments, results and monitor
checks.

Read-only. ``mia autonomous run`` creates runs and ``mia autonomous monitor`` re-checks Validated
hypotheses; the API reports what they produced. Nothing here places an order or converts a
relationship into a trading signal.
"""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mia.api.explorer import get_session
from mia.config import Settings
from mia.db.models import (
    AutonomousRun,
    ResearchExperiment,
    ResearchHypothesis,
    ResearchMonitorCheck,
    ResearchResult,
    ResearchStatusEvent,
)
from mia.research.autonomous.statuses import HYPOTHESIS_STATUSES

router = APIRouter(prefix="/api/autonomous", tags=["autonomous"])

Session = Annotated[AsyncSession, Depends(get_session)]
Limit = Annotated[int, Query(ge=1, le=200)]


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _run_row(r: AutonomousRun) -> dict[str, Any]:
    return {
        "run_id": str(r.id),
        "status": r.status,
        "data_mode": r.data_mode,
        "started_at": _iso(r.started_at),
        "finished_at": _iso(r.finished_at),
        "panel_start": _iso(r.panel_start),
        "panel_end": _iso(r.panel_end),
        "split_date": _iso(r.split_date),
        "holdout_end": _iso(r.holdout_end),
        "candidate_count": r.candidate_count,
        "tested_count": r.tested_count,
        "validated_count": r.validated_count,
        "status_counts": r.status_counts,
        "error": r.error,
    }


@router.get("/runs")
async def list_runs(session: Session, limit: Limit = 20) -> list[dict[str, Any]]:
    rows = (
        (
            await session.execute(
                select(AutonomousRun).order_by(AutonomousRun.started_at.desc()).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [_run_row(r) for r in rows]


@router.get("/runs/{run_id}")
async def run_record(run_id: uuid.UUID, session: Session, request: Request) -> dict[str, Any]:
    """The run summary, and the full archived record when the run completed."""
    row = await session.get(AutonomousRun, run_id)
    if row is None:
        raise HTTPException(404, "no autonomous run with this run_id")
    out = _run_row(row)
    path = _settings(request).data_dir / "research" / "autonomous" / f"{run_id}.json"
    out["record"] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    return out


@router.get("/hypotheses")
async def list_hypotheses(
    session: Session,
    run_id: uuid.UUID | None = None,
    status: Annotated[str | None, Query()] = None,
    limit: Limit = 50,
) -> list[dict[str, Any]]:
    if status is not None and status not in HYPOTHESIS_STATUSES:
        raise HTTPException(422, f"status must be one of {', '.join(HYPOTHESIS_STATUSES)}")
    query = select(ResearchHypothesis)
    if run_id is not None:
        query = query.where(ResearchHypothesis.run_id == run_id)
    if status is not None:
        query = query.where(ResearchHypothesis.status == status)
    query = query.order_by(ResearchHypothesis.rank_score.desc(), ResearchHypothesis.id).limit(limit)
    rows = (await session.execute(query)).scalars().all()
    return [
        {
            "hypothesis_id": str(h.id),
            "run_id": str(h.run_id),
            "hypothesis_key": h.hypothesis_key,
            "rank": h.rank,
            "left_code": h.left_code,
            "right_code": h.right_code,
            "lag_days": h.lag_days,
            "status": h.status,
            "status_reason": h.status_reason,
            "rank_score": h.rank_score,
        }
        for h in rows
    ]


@router.get("/hypotheses/{hypothesis_id}")
async def hypothesis(hypothesis_id: uuid.UUID, session: Session) -> dict[str, Any]:
    """One hypothesis with its status history, experiment design, stage results and monitor
    checks."""
    h = await session.get(ResearchHypothesis, hypothesis_id)
    if h is None:
        raise HTTPException(404, "no hypothesis with this id")
    events = (
        (
            await session.execute(
                select(ResearchStatusEvent)
                .where(ResearchStatusEvent.hypothesis_id == h.id)
                .order_by(ResearchStatusEvent.seq)
            )
        )
        .scalars()
        .all()
    )
    exp = (
        await session.execute(
            select(ResearchExperiment).where(ResearchExperiment.hypothesis_id == h.id)
        )
    ).scalar_one_or_none()
    results: list[ResearchResult] = []
    if exp is not None:
        results = list(
            (
                await session.execute(
                    select(ResearchResult)
                    .where(ResearchResult.experiment_id == exp.id)
                    .order_by(ResearchResult.stage)
                )
            )
            .scalars()
            .all()
        )
    checks = (
        (
            await session.execute(
                select(ResearchMonitorCheck)
                .where(ResearchMonitorCheck.hypothesis_id == h.id)
                .order_by(ResearchMonitorCheck.checked_at)
            )
        )
        .scalars()
        .all()
    )
    return {
        "hypothesis_id": str(h.id),
        "run_id": str(h.run_id),
        "hypothesis_key": h.hypothesis_key,
        "rank": h.rank,
        "left_code": h.left_code,
        "right_code": h.right_code,
        "lag_days": h.lag_days,
        "status": h.status,
        "status_reason": h.status_reason,
        "scores": {
            "rank_score": h.rank_score,
            "novelty": h.novelty,
            "importance": h.importance,
            "testability": h.testability,
        },
        "payload": h.payload,
        "events": [
            {"seq": e.seq, "status": e.status, "reason": e.reason, "created_at": _iso(e.created_at)}
            for e in events
        ],
        "experiment": (
            {"design": exp.design, "data_hash": exp.data_hash} if exp is not None else None
        ),
        "results": [
            {
                "stage": r.stage,
                "n": r.n,
                "r": r.r,
                "p_value": r.p_value,
                "q_value": r.q_value,
                "ci_low": r.ci_low,
                "ci_high": r.ci_high,
                "passed": r.passed,
            }
            for r in results
        ],
        "monitor_checks": [
            {
                "checked_at": _iso(c.checked_at),
                "after_date": _iso(c.after_date),
                "through_date": _iso(c.through_date),
                "decision": c.decision,
                "reason": c.reason,
                "n": c.n,
                "r": c.r,
                "p_value": c.p_value,
                "q_value": c.q_value,
                "data_hash": c.data_hash,
            }
            for c in checks
        ],
    }
