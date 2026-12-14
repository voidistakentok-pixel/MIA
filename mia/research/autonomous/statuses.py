"""Hypothesis statuses, using the labels from the directive."""

from __future__ import annotations

PROPOSED = "Proposed"
AWAITING = "Awaiting data"
TESTING = "Testing"
FAILED = "Failed"
INCONCLUSIVE = "Inconclusive"
VALIDATED = "Validated"
DEGRADED = "Degraded"

HYPOTHESIS_STATUSES: tuple[str, ...] = (
    PROPOSED,
    AWAITING,
    TESTING,
    FAILED,
    INCONCLUSIVE,
    VALIDATED,
    DEGRADED,
)
