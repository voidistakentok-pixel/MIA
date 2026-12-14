"""Load stored SEC facts for one company and expose point-in-time statements.

SEC facts are stored as economic observations under codes of the form
``SEC.CIK{cik:010d}.us-gaap.{concept}.{unit}.{period}``. Each filing contributes one version
per fact, with ``first_available`` set to the filing date plus a two-day lag (see the SEC
source). Nothing here writes to the database.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from mia.fundamentals.statements import Fact, build_statements

TAXONOMY = "us-gaap"
PERIODS = ("Q", "FY", "I")  # plus cumulative durations "D<days>" (for example nine-month YTD)


def _keep(period: str) -> bool:
    return period in PERIODS or (period.startswith("D") and period[1:].isdigit())


def cik_prefix(cik: int) -> str:
    if cik <= 0:
        raise ValueError("CIK must be a positive integer")
    return f"SEC.CIK{cik:010d}.{TAXONOMY}."


def parse_code(code: str, prefix: str) -> tuple[str, str, str]:
    """Split ``<concept>.<unit>.<period>`` from a stored code. Raises if the shape is unexpected."""
    rest = code[len(prefix) :]
    head, period = rest.rsplit(".", 1)
    concept, unit = head.rsplit(".", 1)
    return concept, unit, period


async def load_company_facts(session: AsyncSession, cik: int, as_of: datetime) -> list[Fact]:
    """All stored facts for the company that were public at ``as_of`` (newest version per key)."""
    prefix = cik_prefix(cik)
    rows = (
        (
            await session.execute(
                text(
                    """
                SELECT s.code, o.obs_date, o.value, o.first_available
                FROM economic_observations o
                JOIN economic_series s ON s.id = o.series_id
                WHERE s.code LIKE :pattern AND o.first_available <= :as_of
                """
                ),
                {"pattern": prefix + "%", "as_of": as_of},
            )
        )
        .mappings()
        .all()
    )
    facts: list[Fact] = []
    for row in rows:
        concept, unit, period = parse_code(row["code"], prefix)
        if not _keep(period):
            continue
        facts.append(
            Fact(
                cik=cik,
                concept=concept,
                unit=unit,
                period=period,
                end=row["obs_date"],
                value=float(row["value"]),
                first_available=row["first_available"],
            )
        )
    return facts


async def company_statements(session: AsyncSession, cik: int, as_of: datetime) -> dict[str, Any]:
    facts = await load_company_facts(session, cik, as_of)
    statements = build_statements(facts, as_of)
    known_periods = sorted({f.end for f in facts})
    return {
        "cik": f"{cik:010d}",
        "as_of": as_of.isoformat(),
        "facts_known": len(facts),
        "first_period_end": known_periods[0].isoformat() if known_periods else None,
        "last_period_end": known_periods[-1].isoformat() if known_periods else None,
        **statements,
    }


async def known_companies(session: AsyncSession) -> list[dict[str, Any]]:
    """CIKs that have stored SEC facts, with the number of stored series for each."""
    rows = (
        (
            await session.execute(
                text(
                    """
                SELECT substring(s.code from 'SEC\\.CIK([0-9]{10})\\.') AS cik,
                       count(*) AS series
                FROM economic_series s
                WHERE s.code LIKE 'SEC.CIK%'
                GROUP BY 1
                ORDER BY 1
                """
                )
            )
        )
        .mappings()
        .all()
    )
    return [{"cik": r["cik"], "series": int(r["series"])} for r in rows if r["cik"]]
