"""Agent roster: ask a question, list runs, read a run, recall earlier answers.

Every answer is research output. Claims cite evidence keys; a claim that failed validation is kept
in the run record with its reasons and never appears in the answer. Nothing here places an order.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from mia.agents.memory import recall
from mia.agents.orchestrator import get_run, list_runs, run_question
from mia.agents.roster import ROSTER
from mia.db.session import create_session_factory

router = APIRouter(prefix="/api/agents", tags=["agents"])


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=1000)
    known_at: datetime | None = None


def _factory(request: Request):
    return create_session_factory(request.app.state.engine)


@router.get("/roster")
async def roster() -> list[dict[str, Any]]:
    return [
        {
            "code": agent.spec.code,
            "name": agent.spec.name,
            "responsibility": agent.spec.responsibility,
            "data_access": list(agent.spec.data_access),
            "primary": list(agent.spec.primary),
            "tools": list(agent.spec.tools),
        }
        for agent in ROSTER
    ]


@router.post("/ask")
async def ask(body: AskRequest, request: Request) -> dict[str, Any]:
    """Run the roster on one question. Blocks for at most the run deadline (120 seconds)."""
    result = await run_question(
        _factory(request), body.question, known_at=body.known_at, trigger="api"
    )
    return {
        "run_id": str(result.run_id),
        "status": result.status,
        "answer": result.answer,
        "report_id": str(result.report_id) if result.report_id else None,
        "body": result.body,
    }


@router.get("/runs")
async def runs(request: Request, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return await list_runs(_factory(request), limit)


@router.get("/runs/{run_id}")
async def run(run_id: uuid.UUID, request: Request) -> dict[str, Any]:
    record = await get_run(_factory(request), run_id)
    if record is None:
        raise HTTPException(404, "no agent run with this run_id")
    return record


@router.get("/memory")
async def memory(
    request: Request,
    q: Annotated[str, Query(min_length=3, max_length=1000)],
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> list[dict[str, Any]]:
    async with _factory(request)() as session:
        return await recall(session, q, limit)
