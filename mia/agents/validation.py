"""Deterministic claim review. Every claim from every agent passes through here before it can reach
an answer. The rules are mechanical so that they can be tested and re-run from the stored trace.

Rejected: a cited key that is not in the store; a number in the text that appears in no cited
summary; a direction that has no signed value or contradicts it; trade or allocation language.
Downgraded: an established claim that cites a fitted or unvalidated item, or a non-fact kind.
"""

from __future__ import annotations

import re

from mia.agents.evidence import EvidenceStore
from mia.agents.schemas import SIGNED_FIELDS, VALIDATED_STATUS, Claim, ClaimReview

NUMBER = re.compile(r"\d+(?:\.\d+)?")
TRADE_LANGUAGE = re.compile(
    r"\b(buy|sell|short sell|go long|go short|long position|short position|position size|"
    r"allocat\w*|recommend\w*|target price|price target|stop[- ]loss|take profit|execute|"
    r"trade (?:on|this|now|idea|signal)|trading (?:signal|strategy|idea))\b",
    re.IGNORECASE,
)
# Kinds whose content is a model output or a report, not an observed fact. A claim about them can
# be stated, but it cannot be established.
NON_FACT_KINDS = frozenset({"market_regime", "regime_history", "news_item", "geopolitical_item"})


def _numbers(text: str) -> set[str]:
    return set(NUMBER.findall(text))


def _signs(items: list) -> list[float]:
    found = []
    for item in items:
        for field in SIGNED_FIELDS:
            value = item.values.get(field)
            if value is not None:
                found.append(float(value))
    return found


def review(claim: Claim, store: EvidenceStore) -> ClaimReview:
    reasons: list[str] = []
    rejected = False
    items = []
    missing = [key for key in claim.evidence_keys if key not in store.items]
    if missing:
        rejected = True
        reasons.append(f"cites keys not in the store: {', '.join(missing[:3])}")
    else:
        items = [store.items[key] for key in claim.evidence_keys]

    if not rejected:
        allowed = set()
        for item in items:
            allowed |= _numbers(item.summary)
            allowed |= _numbers(item.key)
        stray = sorted(_numbers(claim.text) - allowed)
        if stray:
            rejected = True
            reasons.append(f"numbers not found in the cited evidence: {', '.join(stray[:4])}")

        if claim.direction in ("up", "down"):
            signs = _signs(items)
            wanted = 1.0 if claim.direction == "up" else -1.0
            if not signs:
                rejected = True
                reasons.append("direction given but no cited item has a signed value")
            elif not any(s * wanted > 0 for s in signs):
                rejected = True
                reasons.append("direction contradicts the signed value of every cited item")
        elif claim.direction == "flat" and not any(s == 0 for s in _signs(items)):
            rejected = True
            reasons.append("direction flat but no cited item has a zero change")

    if TRADE_LANGUAGE.search(claim.text) or TRADE_LANGUAGE.search(claim.uncertainty):
        rejected = True
        reasons.append("trade or allocation language is outside the research scope")

    final = claim
    if not rejected and claim.confidence == "established":
        blockers = []
        for item in items:
            if item.kind in VALIDATED_STATUS:
                want = VALIDATED_STATUS[item.kind]
                if item.values.get("status") != want:
                    blockers.append(f"{item.key} is {item.values.get('status')}, not {want}")
            elif item.kind in NON_FACT_KINDS:
                blockers.append(f"{item.key} is a {item.kind.replace('_', ' ')}, not a fact")
        if blockers:
            final = claim.model_copy(update={"confidence": "exploratory"})
            reasons.append("downgraded to exploratory: " + "; ".join(blockers[:3]))

    return ClaimReview(
        claim_id=claim.claim_id,
        agent=claim.agent,
        verdict="rejected" if rejected else "accepted",
        reasons=reasons,
        claim=final,
    )


def validate_claims(claims: list[Claim], store: EvidenceStore) -> list[ClaimReview]:
    return [review(claim, store) for claim in claims]
