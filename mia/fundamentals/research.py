"""Company research summary: trend, coverage and valuation, built from stored statements.

Every figure traces to a stored SEC fact known at ``as_of``. Missing metrics are listed rather than
estimated, and each multiple carries the basis it was computed on (see ``valuation``).
"""

from __future__ import annotations

from typing import Any

from mia.fundamentals.statements import METRICS

TREND_METRICS = ("revenue", "operating_income", "net_income", "free_cash_flow")
TREND_QUARTERS = 8


def _coverage(latest: dict[str, Any]) -> dict[str, Any]:
    values = latest["values"]
    missing = [m.name for m in METRICS if values.get(m.name) is None]
    return {
        "metrics_total": len(METRICS),
        "metrics_present": len(METRICS) - len(missing),
        "missing": missing,
    }


def _trend(quarters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The most recent quarters, oldest first, for charting."""
    out = []
    for row in reversed(quarters[:TREND_QUARTERS]):
        out.append(
            {
                "end": row["end"],
                "period": row.get("period"),
                **{m: row["values"].get(m) for m in TREND_METRICS},
            }
        )
    return out


def company_research(
    cik: str, statements: dict[str, Any], valuation_view: dict[str, Any]
) -> dict[str, Any]:
    quarters = statements.get("quarterly") or []
    annual = statements.get("annual") or []
    if not quarters:
        return {"cik": cik, "status": "no_statements", "as_of": statements.get("as_of")}
    latest = quarters[0]
    return {
        "cik": cik,
        "status": "ok",
        "as_of": statements.get("as_of"),
        "facts_known": statements.get("facts_known"),
        "latest_quarter": {
            "end": latest["end"],
            "known_at": latest["known_at"],
            "values": latest["values"],
            "basis": latest["basis"],
            "growth": latest.get("growth"),
        },
        "ttm": latest.get("ttm"),
        "ratios": latest.get("ratios"),
        "ratios_basis": latest.get("ratios_basis"),
        "latest_fiscal_year": annual[0] if annual else None,
        "trend": _trend(quarters),
        "coverage": _coverage(latest),
        "valuation": valuation_view,
    }
