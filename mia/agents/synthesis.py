"""Turn validated claims into a plain answer. Only accepted claims reach the answer text; rejected
claims stay in the run trace. The answer states what is missing as plainly as what was found."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from mia.agents.classifier import Plan
from mia.agents.schemas import AgentResult, Claim, ClaimReview

LIST_LIMIT = 12
DISCLAIMER = "Research output only. It does not recommend or size any trade."


@dataclass
class Synthesis:
    answer: str
    established: list[Claim]
    exploratory: list[Claim]
    contradictions: list[dict]
    gaps: list[str]
    rejected: int
    downgraded: int


def contradictions(accepted: list[Claim]) -> list[dict]:
    """Two accepted claims with opposite directions that cite the same evidence key."""
    by_key: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for claim in accepted:
        if claim.direction in ("up", "down"):
            for key in claim.evidence_keys:
                by_key[key][claim.direction].append(claim.claim_id)
    return [
        {"evidence_key": key, "up": dirs["up"], "down": dirs["down"]}
        for key, dirs in sorted(by_key.items())
        if dirs["up"] and dirs["down"]
    ]


def _lines(claims: list[Claim]) -> list[str]:
    out = []
    for claim in claims[:LIST_LIMIT]:
        out.append(f"- {claim.text} [{', '.join(claim.evidence_keys)}]")
    if len(claims) > LIST_LIMIT:
        out.append(f"- and {len(claims) - LIST_LIMIT} more; see the report body.")
    return out


def synthesise(
    question: str,
    plan: Plan,
    results: list[AgentResult],
    reviews: list[ClaimReview],
) -> Synthesis:
    accepted = [r.claim for r in reviews if r.verdict == "accepted"]
    established = [c for c in accepted if c.confidence == "established"]
    exploratory = [c for c in accepted if c.confidence == "exploratory"]
    rejected = sum(1 for r in reviews if r.verdict == "rejected")
    asked = {c.claim_id: c.confidence for result in results for c in result.claims}
    downgraded = sum(
        1
        for r in reviews
        if r.verdict == "accepted" and asked.get(r.claim_id) != r.claim.confidence
    )
    found = contradictions(accepted)
    gaps: list[str] = []
    for result in results:
        for gap in result.gaps:
            if gap not in gaps:
                gaps.append(gap)

    lines = [f"Question: {question}", f"Topics: {', '.join(plan.topics)}", ""]
    if not accepted:
        lines.append("No claim passed validation, so this run states no finding.")
    if established:
        lines.append(f"Established findings ({len(established)}):")
        lines += _lines(established)
        lines.append("")
    if exploratory:
        lines.append(f"Exploratory findings ({len(exploratory)}):")
        lines += _lines(exploratory)
        lines.append("")
    if found:
        lines.append("Contradictions between accepted claims:")
        for item in found:
            lines.append(
                f"- {item['evidence_key']}: up {len(item['up'])}, down {len(item['down'])}"
            )
        lines.append("")
    else:
        lines.append("Contradictions: none between accepted claims.")
    if gaps:
        lines.append("Gaps in the evidence:")
        lines += [f"- {gap}" for gap in gaps[:LIST_LIMIT]]
        lines.append("")
    lines.append(f"Claims rejected by validation: {rejected}.")
    lines.append(DISCLAIMER)
    return Synthesis(
        answer="\n".join(lines),
        established=established,
        exploratory=exploratory,
        contradictions=found,
        gaps=gaps,
        rejected=rejected,
        downgraded=downgraded,
    )
