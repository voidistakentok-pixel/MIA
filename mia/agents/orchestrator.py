"""Answer one question with the agent roster.

Flow: classify the question, load each selected agent's primary evidence as of the origin, run the
agents concurrently (round 1), grant any evidence requests that fall inside an agent's data access
and load those kinds (round 2), re-run only the agents that were granted data, validate every claim
against the store, synthesise, and persist the run, its outputs and the report.

Agents are pure functions over the loaded store, so they run in threads without touching the
database. Database reads happen one at a time on a single session.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mia.agents.base import execute
from mia.agents.classifier import classify
from mia.agents.evidence import EvidenceStore
from mia.agents.memory import recall, remember
from mia.agents.retrieval import load_kinds
from mia.agents.roster import AGENTS
from mia.agents.schemas import AgentResult, Claim, ClaimReview
from mia.agents.synthesis import synthesise
from mia.agents.validation import validate_claims
from mia.db.models import AgentOutput, AgentRun, ResearchReport
from mia.market.queries import utc

DEADLINE_S = 120.0
MAX_ROUNDS = 2
CONCURRENCY = 4
MAX_GRANTS_PER_AGENT = 3

SessionFactory = async_sessionmaker[AsyncSession]


@dataclass
class AnswerResult:
    run_id: uuid.UUID
    status: str
    answer: str
    report_id: uuid.UUID | None = None
    body: dict[str, Any] = field(default_factory=dict)


def _timed_out(code: str, round_no: int, reason: str) -> AgentResult:
    return AgentResult(agent=code, round=round_no, status="timed_out", error=reason)


async def _run_round(
    agent_codes: list[str], store: EvidenceStore, round_no: int, deadline: float
) -> dict[str, AgentResult]:
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(code: str) -> AgentResult:
        agent = AGENTS[code]
        async with gate:
            left = deadline - time.monotonic()
            if left <= 0:
                return _timed_out(code, round_no, "run deadline reached before the agent started")
            try:
                return await asyncio.wait_for(
                    asyncio.to_thread(execute, agent, store, round_no),
                    timeout=min(agent.spec.timeout_s, left),
                )
            except TimeoutError:
                return _timed_out(code, round_no, "agent exceeded its time limit")

    results = await asyncio.gather(*(one(code) for code in agent_codes))
    return {result.agent: result for result in results}


async def _load_into(
    session_factory: SessionFactory, store: EvidenceStore, kinds: list[str], origin: datetime
) -> None:
    kinds = [k for k in kinds if k not in store.loaded_kinds]
    if not kinds:
        return
    async with session_factory() as session:
        loaded = await load_kinds(session, kinds, origin)
    for kind in kinds:
        items, gaps = loaded[kind]
        store.add(kind, items, gaps)


def _grants(results: dict[str, AgentResult], store: EvidenceStore) -> dict[str, list[str]]:
    """Requested kinds that are inside the requesting agent's data access and not yet loaded."""
    granted: dict[str, list[str]] = {}
    for code, result in results.items():
        allowed = set(AGENTS[code].spec.data_access)
        wanted: list[str] = []
        for request in result.evidence_requests:
            if request.kind in allowed and request.kind not in store.loaded_kinds:
                if request.kind not in wanted:
                    wanted.append(request.kind)
        if wanted:
            granted[code] = wanted[:MAX_GRANTS_PER_AGENT]
    return granted


async def run_question(
    session_factory: SessionFactory,
    question: str,
    *,
    known_at: datetime | None = None,
    trigger: str = "request",
) -> AnswerResult:
    text = question.strip()
    if not text:
        raise ValueError("question must not be empty")
    origin = utc(known_at)
    plan = classify(text)
    selected = list(plan.agents)
    started = datetime.now(UTC)
    deadline = time.monotonic() + DEADLINE_S

    run = AgentRun(
        question=text,
        trigger=trigger,
        topics=list(plan.topics),
        selected_agents=selected,
        status="running",
        known_at=origin,
        started_at=started,
    )
    async with session_factory() as session:
        session.add(run)
        await session.commit()
        recalled = await recall(session, text)

    store = EvidenceStore()
    all_results: list[AgentResult] = []
    try:
        primary = sorted({k for code in selected for k in AGENTS[code].spec.primary})
        await _load_into(session_factory, store, primary, origin)

        round_one = await _run_round(selected, store, 1, deadline)
        all_results.extend(round_one.values())
        final: dict[str, AgentResult] = dict(round_one)
        rounds = 1

        if MAX_ROUNDS >= 2:
            granted = _grants(round_one, store)
            if granted and time.monotonic() < deadline:
                kinds = sorted({k for ks in granted.values() for k in ks})
                await _load_into(session_factory, store, kinds, origin)
                round_two = await _run_round(sorted(granted), store, 2, deadline)
                all_results.extend(round_two.values())
                final.update(round_two)
                rounds = 2

        ordered = [final[code] for code in selected]
        claims: list[Claim] = [c for res in ordered for c in res.claims]
        reviews: list[ClaimReview] = validate_claims(claims, store)
        syn = synthesise(text, plan, ordered, reviews)
        accepted = [r.claim for r in reviews if r.verdict == "accepted"]
        failed = [res for res in ordered if res.status in ("failed", "timed_out")]
        status = "partial" if failed else "completed"

        body: dict[str, Any] = {
            "question": text,
            "known_at": origin.isoformat(),
            "plan": {"topics": list(plan.topics), "agents": selected, "reasons": plan.reasons},
            "rounds": rounds,
            "evidence_loaded": sorted(store.loaded_kinds),
            "evidence_items": len(store.items),
            "agents": [
                {
                    "agent": res.agent,
                    "round": res.round,
                    "status": res.status,
                    "claims": len(res.claims),
                    "gaps": res.gaps,
                    "error": res.error,
                }
                for res in ordered
            ],
            "accepted": [c.model_dump() for c in accepted],
            "rejected": [
                {
                    "claim_id": r.claim_id,
                    "agent": r.agent,
                    "text": r.claim.text,
                    "reasons": r.reasons,
                }
                for r in reviews
                if r.verdict == "rejected"
            ],
            "contradictions": syn.contradictions,
            "gaps": syn.gaps,
            "downgraded": syn.downgraded,
            "recalled": recalled,
        }

        async with session_factory() as session:
            report = ResearchReport(
                kind="agent_answer",
                run_id=run.id,
                title=text[:500],
                answer=syn.answer,
                body=body,
            )
            session.add(report)
            await session.flush()
            session.add_all(
                AgentOutput(
                    run_id=run.id,
                    agent_code=res.agent,
                    round=res.round,
                    status=res.status,
                    claims=[c.model_dump() for c in res.claims],
                    gaps=list(res.gaps),
                    evidence_requests=[r.model_dump() for r in res.evidence_requests],
                    evidence_used=list(res.evidence_used),
                    payload=dict(res.payload),
                    log=list(res.log),
                    error=res.error,
                    duration_ms=res.duration_ms,
                )
                for res in all_results
            )
            await remember(
                session,
                report_id=report.id,
                question=text,
                topics=list(plan.topics),
                answer=syn.answer,
                evidence_keys=[k for c in accepted for k in c.evidence_keys],
                known_at=origin,
            )
            db_run = await session.get(AgentRun, run.id)
            assert db_run is not None
            db_run.status = status
            db_run.rounds = rounds
            db_run.finished_at = datetime.now(UTC)
            db_run.trace = {
                "deadline_s": DEADLINE_S,
                "reviews": [r.model_dump() for r in reviews],
                "contradictions": syn.contradictions,
            }
            await session.commit()
        return AnswerResult(
            run_id=run.id,
            status=status,
            answer=syn.answer,
            report_id=report.id,
            body=body,
        )
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"[:1000]
        async with session_factory() as session:
            db_run = await session.get(AgentRun, run.id)
            if db_run is not None:
                db_run.status = "failed"
                db_run.error = message
                db_run.finished_at = datetime.now(UTC)
                await session.commit()
        return AnswerResult(
            run_id=run.id,
            status="failed",
            answer=f"The run failed before an answer was written: {message}",
        )


async def list_runs(session_factory: SessionFactory, limit: int = 20) -> list[dict[str, Any]]:
    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(AgentRun).order_by(AgentRun.started_at.desc()).limit(limit)
                )
            )
            .scalars()
            .all()
        )
    return [
        {
            "run_id": str(r.id),
            "question": r.question,
            "status": r.status,
            "topics": r.topics,
            "rounds": r.rounds,
            "known_at": r.known_at.isoformat(),
            "started_at": r.started_at.isoformat(),
            "finished_at": r.finished_at.isoformat() if r.finished_at else None,
        }
        for r in rows
    ]


async def get_run(session_factory: SessionFactory, run_id: uuid.UUID) -> dict[str, Any] | None:
    async with session_factory() as session:
        run = await session.get(AgentRun, run_id)
        if run is None:
            return None
        outputs = (
            (
                await session.execute(
                    select(AgentOutput)
                    .where(AgentOutput.run_id == run_id)
                    .order_by(AgentOutput.round, AgentOutput.agent_code)
                )
            )
            .scalars()
            .all()
        )
        report = (
            (await session.execute(select(ResearchReport).where(ResearchReport.run_id == run_id)))
            .scalars()
            .first()
        )
    return {
        "run_id": str(run.id),
        "question": run.question,
        "status": run.status,
        "error": run.error,
        "topics": run.topics,
        "selected_agents": run.selected_agents,
        "rounds": run.rounds,
        "known_at": run.known_at.isoformat(),
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "trace": run.trace,
        "outputs": [
            {
                "agent": o.agent_code,
                "round": o.round,
                "status": o.status,
                "claims": o.claims,
                "gaps": o.gaps,
                "evidence_requests": o.evidence_requests,
                "evidence_used": o.evidence_used,
                "error": o.error,
                "duration_ms": o.duration_ms,
            }
            for o in outputs
        ],
        "report": (
            {"report_id": str(report.id), "answer": report.answer, "body": report.body}
            if report
            else None
        ),
    }
