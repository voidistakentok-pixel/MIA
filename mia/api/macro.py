"""Macroeconomic analysis: overview, Treasury curve, and revision history. Read-only.

Every endpoint takes ``as_of`` (ISO 8601, default now) and reports only data first available
by then.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from mia.api.explorer import AsOf, Session, as_of_instant
from mia.macro.curve import curve_history, curve_on
from mia.macro.overview import overview
from mia.macro.revisions import revision_detail, revision_summary
from mia.macro.store import load_macro_versions

router = APIRouter(prefix="/api/macro", tags=["macro"])

Codes = Annotated[
    str | None, Query(description="Comma-separated series codes, e.g. FRED.DGS10,BLS.UNRATE")
]


def _codes(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [c.strip() for c in value.split(",") if c.strip()]


@router.get("/overview")
async def macro_overview(
    session: Session, as_of: AsOf = None, codes: Codes = None
) -> dict[str, Any]:
    when = as_of_instant(as_of)
    frame = await load_macro_versions(session, when, _codes(codes))
    series = overview(frame, when)
    return {"as_of": when.isoformat(), "count": len(series), "series": series}


@router.get("/yield-curve")
async def yield_curve(session: Session, as_of: AsOf = None) -> dict[str, Any]:
    when = as_of_instant(as_of)
    frame = await load_macro_versions(session, when, None)
    return curve_on(frame, when)


@router.get("/yield-curve/history")
async def yield_curve_history(
    session: Session,
    as_of: AsOf = None,
    start: date | None = None,
    end: date | None = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 1000,
) -> dict[str, Any]:
    if start and end and start > end:
        raise HTTPException(422, "start is after end")
    when = as_of_instant(as_of)
    frame = await load_macro_versions(session, when, None)
    rows = curve_history(frame, when, start=start, end=end, limit=limit)
    return {"as_of": when.isoformat(), "count": len(rows), "rows": rows}


@router.get("/revisions")
async def revisions(session: Session, as_of: AsOf = None) -> dict[str, Any]:
    when = as_of_instant(as_of)
    frame = await load_macro_versions(session, when, None)
    return {"as_of": when.isoformat(), "series": revision_summary(frame, when)}


@router.get("/revisions/{code}")
async def revisions_for_series(
    code: str,
    session: Session,
    as_of: AsOf = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> dict[str, Any]:
    when = as_of_instant(as_of)
    frame = await load_macro_versions(session, when, [code])
    detail = revision_detail(frame, code, when, limit=limit)
    if detail["status"] == "not_found":
        raise HTTPException(404, f"no macro series {code} known at {when.isoformat()}")
    return {"as_of": when.isoformat(), **detail}
