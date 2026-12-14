"""Agent base class and the wrapper that runs one agent over one evidence view.

Every agent is a dataclass-style spec plus an ``analyse`` method that reads evidence through its
view and returns claims. The wrapper, not the agent, enforces the rules that matter: a claim may
cite only keys the agent read, claims are numbered, output is capped, and failures become a status
instead of an exception.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import ClassVar

from pydantic import ValidationError

from mia.agents.evidence import EvidenceStore, EvidenceView
from mia.agents.schemas import AgentResult, AnalysisOutput, Claim

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentSpec:
    code: str
    name: str
    responsibility: str
    data_access: tuple[str, ...]
    primary: tuple[str, ...]
    tools: tuple[str, ...] = ("evidence_view", "claim_builder")
    max_evidence: int = 60
    max_claims: int = 8
    timeout_s: float = 20.0


def make_claim(view: EvidenceView, **kwargs: object) -> Claim | None:
    """Build a claim, or log why it was rejected in the agent's own log."""
    try:
        return Claim(**kwargs)  # type: ignore[arg-type]
    except ValidationError as exc:
        view.log.append(f"claim not built: {exc.errors()[0]['msg']}")
        return None


class Agent:
    spec: ClassVar[AgentSpec]

    def analyse(self, view: EvidenceView) -> AnalysisOutput:  # pragma: no cover - overridden
        raise NotImplementedError


def execute(agent: Agent, store: EvidenceStore, round_no: int) -> AgentResult:
    """Run one agent over the store for one round. Never raises for agent-level failures."""
    spec = agent.spec
    view = EvidenceView(spec.data_access, store, spec.max_evidence)
    started = time.perf_counter()

    def elapsed() -> int:
        return int((time.perf_counter() - started) * 1000)

    try:
        output = agent.analyse(view)
    except Exception as exc:  # an agent bug is recorded, not propagated
        logger.warning("agent %s failed: %s", spec.code, exc)
        return AgentResult(
            agent=spec.code,
            round=round_no,
            status="failed",
            evidence_requests=view.requests,
            evidence_used=sorted(view.read_keys),
            log=view.log,
            error=f"{type(exc).__name__}: {exc}"[:500],
            duration_ms=elapsed(),
        )

    kept: list[Claim] = []
    for claim in output.claims:
        unread = [key for key in claim.evidence_keys if key not in view.read_keys]
        if unread:
            view.log.append(f"dropped a claim citing unread evidence: {', '.join(unread[:3])}")
            continue
        if len(kept) >= spec.max_claims:
            view.log.append(f"claim cap of {spec.max_claims} reached; extra claims dropped")
            break
        kept.append(claim)

    numbered = [
        claim.model_copy(update={"agent": spec.code, "claim_id": f"{spec.code}-r{round_no}-{i}"})
        for i, claim in enumerate(kept, start=1)
    ]
    gaps = list(dict.fromkeys(output.gaps))
    if numbered:
        status = "completed"
    elif gaps:
        status = "blocked"
    else:
        status = "completed"
    return AgentResult(
        agent=spec.code,
        round=round_no,
        status=status,
        claims=numbered,
        gaps=gaps,
        evidence_requests=view.requests,
        evidence_used=sorted(view.read_keys),
        payload=output.payload,
        log=view.log,
        duration_ms=elapsed(),
    )
