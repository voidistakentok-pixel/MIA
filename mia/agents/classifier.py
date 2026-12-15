"""Route a question to topics and agents with fixed keyword rules.

The routing is deterministic and visible: the answer records which topics matched and why. A
question that matches nothing gets the general roster rather than a silent empty run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mia.agents.roster import ROSTER

TOPIC_RULES: dict[str, tuple[str, tuple[str, ...]]] = {
    "market": (
        r"\b(price|prices|stock|stocks|index|trend|volatility|regime|regimes|market|industr\w*|sectors?)\b",
        ("market_historian", "technical_researcher"),
    ),
    "macro": (
        r"\b(inflation|cpi|rates?|unemployment|payrolls?|gdp|treasur\w*|yields?|fed|macro|economic\w*|economy)\b",
        ("macro_researcher",),
    ),
    "analogs": (
        r"\b(resembl\w*|similar\w*|analog\w*|comparable)\b",
        ("market_historian", "pattern_discovery"),
    ),
    "explanations": (
        r"\b(alternatives?|explanations?|evidence|supports?|confound\w*)\b",
        ("risk_researcher", "quantitative_researcher", "alternative_explanations"),
    ),
    "company": (
        r"\b(company|companies|earnings|revenue|filings?|sec|10-k|10-q|cik|balance sheet)\b",
        ("company_analyst",),
    ),
    "relationship": (
        r"\b(correlat\w*|relationships?|pairs?|co-?move\w*|lead|lags?)\b",
        ("quantitative_researcher", "pattern_discovery"),
    ),
    "cross_asset": (
        r"\b(cross-?asset|oil|dollar|usd|vix|credit spreads?|gold)\b",
        ("cross_asset_researcher", "quantitative_researcher"),
    ),
    "forecast": (
        r"\b(forecasts?|forecasting|predict\w*|skill|benchmark|holdout)\b",
        ("forecast_researcher",),
    ),
    "futures": (r"\b(futures|cftc|positioning|commitments?)\b", ("futures_researcher",)),
    "options": (r"\b(options?|implied vol\w*|skew|puts?|calls?)\b", ("options_researcher",)),
    "news": (r"\b(news|headlines?|press)\b", ("news_intelligence",)),
    "geopolitics": (
        r"\b(geopolitic\w*|sanctions?|wars?|elections?|conflicts?)\b",
        ("geopolitical_intelligence",),
    ),
    "events": (
        r"\b(events?|fomc|calendar|upcoming|announcements?|releases?)\b",
        ("event_intelligence",),
    ),
    "risk": (
        r"\b(risks?|drawdowns?|data quality|stale|quality|missing)\b",
        ("risk_researcher",),
    ),
    "patterns": (
        r"\b(patterns?|streaks?|recurring|discover\w*|hypothes\w*)\b",
        ("pattern_discovery", "market_historian"),
    ),
}

GENERAL_AGENTS: tuple[str, ...] = (
    "market_historian",
    "macro_researcher",
    "quantitative_researcher",
    "forecast_researcher",
    "event_intelligence",
    "risk_researcher",
)


@dataclass(frozen=True)
class Plan:
    question: str
    topics: tuple[str, ...]
    agents: tuple[str, ...]
    reasons: dict[str, str] = field(default_factory=dict)


def classify(question: str) -> Plan:
    text = question.lower()
    topics: list[str] = []
    chosen: set[str] = set()
    reasons: dict[str, str] = {}
    for topic, (pattern, agents) in TOPIC_RULES.items():
        match = re.search(pattern, text)
        if match:
            topics.append(topic)
            chosen.update(agents)
            reasons[topic] = f"question mentions '{match.group(0)}'"
    if not topics:
        chosen.update(GENERAL_AGENTS)
        reasons["general"] = "no topic keyword matched; the general roster was used"
    # Risk review applies to every answer so that data gaps are always stated.
    chosen.add("risk_researcher")
    order = [agent.spec.code for agent in ROSTER if agent.spec.code in chosen]
    order = [code for code in order if code != "independent_validation"]
    return Plan(
        question=question,
        topics=tuple(topics or ["general"]),
        agents=tuple(order + ["independent_validation"]),
        reasons=reasons,
    )
