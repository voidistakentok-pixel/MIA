"""Rule-based classification of events into categories and candidate transmission channels.

The mapping is a fixed table written from the event type alone. It does not read the outcome
and assigns no expected direction: ``direction`` is always ``not_assigned``. A channel is a
hypothesis about where an event could matter, to be tested by the research layer, not a result.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Classification:
    category: str
    channels: tuple[str, ...]
    description: str


CLASSIFICATIONS: dict[str, Classification] = {
    "fed_press_release": Classification(
        "central_bank_communication",
        ("rates", "usd", "equity_risk"),
        "Federal Reserve press release",
    ),
    "fomc_meeting": Classification(
        "monetary_policy_decision",
        ("rates", "usd", "equity_risk", "volatility"),
        "FOMC meeting (decision and projections on the final day)",
    ),
    "earnings_expected": Classification(
        "earnings_calendar", ("single_name_equity",), "Estimated earnings report date"
    ),
    "earnings_release": Classification(
        "earnings", ("single_name_equity", "sector"), "Earnings report"
    ),
    "non_reliance_restatement": Classification(
        "accounting_integrity",
        ("single_name_equity", "credit"),
        "Non-reliance on previously issued financial statements",
    ),
    "auditor_change": Classification(
        "accounting_integrity", ("single_name_equity",), "Change in certifying accountant"
    ),
    "officer_director_change": Classification(
        "governance", ("single_name_equity",), "Change in officers or directors"
    ),
    "material_agreement": Classification(
        "contracts", ("single_name_equity", "credit"), "Entry into a material agreement"
    ),
    "agreement_termination": Classification(
        "contracts", ("single_name_equity", "credit"), "Termination of a material agreement"
    ),
    "bankruptcy": Classification(
        "distress", ("credit", "single_name_equity"), "Bankruptcy or receivership"
    ),
    "acquisition_disposition": Classification(
        "m_and_a", ("single_name_equity", "sector"), "Acquisition or disposition of assets"
    ),
    "listing_notice": Classification(
        "listing", ("single_name_equity",), "Listing or delisting notice"
    ),
    "change_in_control": Classification("governance", ("single_name_equity",), "Change in control"),
    "shareholder_vote": Classification(
        "governance", ("single_name_equity",), "Matters submitted to shareholder vote"
    ),
    "other_8k": Classification("other_disclosure", (), "Other current report item"),
}


def classify(event_type: str) -> dict[str, Any]:
    """Category, candidate channels and the explicit absence of a direction for one event type."""
    c = CLASSIFICATIONS.get(event_type)
    if c is None:
        return {
            "category": "unclassified",
            "channels": [],
            "description": event_type,
            "direction": "not_assigned",
        }
    return {
        "category": c.category,
        "channels": list(c.channels),
        "description": c.description,
        "direction": "not_assigned",
    }
