"""Company fundamentals from SEC filings: statements, valuation and research. Read-only.

Companies are keyed by their ten-digit CIK. Figures reflect only the filings public at ``as_of``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path

from mia.api.explorer import AsOf, Session, as_of_instant
from mia.fundamentals.research import company_research
from mia.fundamentals.store import company_statements, known_companies
from mia.fundamentals.valuation import latest_raw_close, valuation

router = APIRouter(prefix="/api/companies", tags=["companies"])

CIK = Annotated[str, Path(pattern=r"^[0-9]{1,10}$", description="SEC CIK, up to ten digits")]


async def _statements(session: Session, cik: str, when: datetime) -> dict[str, Any]:
    statements = await company_statements(session, int(cik), when)
    if statements["facts_known"] == 0:
        raise HTTPException(404, f"no SEC facts for CIK {cik} known at {when.isoformat()}")
    return statements


@router.get("")
async def list_companies(session: Session) -> dict[str, Any]:
    companies = await known_companies(session)
    return {"count": len(companies), "companies": companies}


@router.get("/{cik}/statements")
async def statements(session: Session, cik: CIK, as_of: AsOf = None) -> dict[str, Any]:
    when = as_of_instant(as_of)
    return await _statements(session, cik, when)


@router.get("/{cik}/valuation")
async def company_valuation(session: Session, cik: CIK, as_of: AsOf = None) -> dict[str, Any]:
    when = as_of_instant(as_of)
    statements_view = await _statements(session, cik, when)
    price = await latest_raw_close(session, f"{int(cik):010d}", when)
    return {"cik": f"{int(cik):010d}", **valuation(statements_view, price, when)}


@router.get("/{cik}/research")
async def research(session: Session, cik: CIK, as_of: AsOf = None) -> dict[str, Any]:
    when = as_of_instant(as_of)
    statements_view = await _statements(session, cik, when)
    price = await latest_raw_close(session, f"{int(cik):010d}", when)
    valuation_view = valuation(statements_view, price, when)
    return company_research(f"{int(cik):010d}", statements_view, valuation_view)
