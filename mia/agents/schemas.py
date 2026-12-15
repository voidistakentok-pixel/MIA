"""Shared objects for the agent roster: evidence items, claims, requests, results and reviews.

Evidence items are plain dataclasses built by the retrieval layer and never mutated by an agent.
Claims and results are pydantic models so that anything written to the database or the API has
been checked against a schema.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Direction = Literal["up", "down", "flat", "none"]
Confidence = Literal["established", "exploratory"]
AgentStatus = Literal["completed", "blocked", "failed", "timed_out"]
Verdict = Literal["accepted", "rejected"]

# Evidence kinds an agent may read. Each kind is loaded by mia.agents.retrieval.
EVIDENCE_KINDS: tuple[str, ...] = (
    "market_regime",
    "regime_history",
    "price_bar",
    "economic_observation",
    "futures_position",
    "asset_relationship",
    "forecast_evaluation",
    "market_event",
    "company_statement",
    "data_quality_check",
    "news_item",
    "geopolitical_item",
    "options_snapshot",
    "historical_analog",
)

# Value fields that carry a sign. A direction on a claim must agree with one of these.
SIGNED_FIELDS: tuple[str, ...] = ("change", "correlation", "skill")

# Relationship and forecast statuses that are the only ones allowed to support an established claim.
VALIDATED_STATUS: dict[str, str] = {
    "asset_relationship": "confirmed_out_of_sample",
    "forecast_evaluation": "passed",
}


@dataclass
class EvidenceItem:
    key: str
    kind: str
    source: str
    summary: str
    values: dict[str, Any]
    observed_at: str | None
    first_available: str | None
    content_hash: str


def make_item(
    kind: str,
    natural_id: str,
    *,
    source: str,
    summary: str,
    values: dict[str, Any] | None = None,
    observed_at: str | None = None,
    first_available: str | None = None,
) -> EvidenceItem:
    key = f"{kind}:{natural_id}"
    payload = {"key": key, "summary": summary, "values": values or {}}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    return EvidenceItem(
        key=key,
        kind=kind,
        source=source,
        summary=summary,
        values=dict(values or {}),
        observed_at=observed_at,
        first_available=first_available,
        content_hash=digest[:16],
    )


def fmt(value: Any, digits: int = 2) -> str:
    """Format a number the same way in evidence summaries and in claims, so the validator can
    match them. Missing values print as n/a."""
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return f"{float(value):.{digits}f}"
    return str(value)


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=10, max_length=600)
    subject: str = Field(min_length=1, max_length=96)
    direction: Direction = "none"
    evidence_keys: list[str] = Field(min_length=1, max_length=12)
    confidence: Confidence
    uncertainty: str = Field(min_length=10, max_length=400)
    agent: str = ""
    claim_id: str = ""


class EvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=48)
    reason: str = Field(min_length=1, max_length=200)


class AgentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: str
    round: int
    status: AgentStatus
    claims: list[Claim] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    evidence_requests: list[EvidenceRequest] = Field(default_factory=list)
    evidence_used: list[str] = Field(default_factory=list)
    payload: dict[str, Any] = Field(default_factory=dict)
    log: list[str] = Field(default_factory=list)
    error: str | None = None
    duration_ms: int = 0


class ClaimReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_id: str
    agent: str
    verdict: Verdict
    reasons: list[str] = Field(default_factory=list)
    claim: Claim


@dataclass
class AnalysisOutput:
    """What an agent's ``analyse`` method returns before the framework checks it."""

    claims: list[Claim] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)
