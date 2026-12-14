"""Valuation multiples for one company at an instant.

Market value needs a price. A price is the latest raw (unadjusted) close known at ``as_of`` for the
asset with this CIK. Raw close is paired with the shares outstanding reported in the same period,
so market capitalisation is the value the market actually paid at that time. Adjusted prices are
not used here, because they would mix share counts from different dates.

When no price is stored the status is ``price_required``: the fundamentals are still reported, but
no multiple is invented.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def latest_raw_close(
    session: AsyncSession, cik: str, as_of: datetime
) -> dict[str, Any] | None:
    """The newest raw close for the asset carrying this CIK, known at ``as_of``."""
    row = (
        (
            await session.execute(
                text(
                    """
                SELECT mp.price_date, mp.close, mp.source_code, mp.first_available
                FROM asset_identifiers ai
                JOIN market_prices mp ON mp.asset_id = ai.asset_id
                WHERE ai.id_type = 'cik' AND ai.id_value = :cik
                  AND (ai.valid_from IS NULL OR ai.valid_from <= :day)
                  AND (ai.valid_to IS NULL OR ai.valid_to >= :day)
                  AND mp.adjustment = 'raw'
                  AND mp.price_date <= :day AND mp.first_available <= :as_of
                ORDER BY mp.price_date DESC, mp.first_available DESC
                LIMIT 1
                """
                ),
                {"cik": cik, "day": as_of.date(), "as_of": as_of},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return {
        "price_date": row["price_date"],
        "close": float(row["close"]),
        "source_code": row["source_code"],
        "first_available": row["first_available"],
    }


def _div(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return num / den


def valuation(
    statements: dict[str, Any], price: dict[str, Any] | None, as_of: datetime
) -> dict[str, Any]:
    """Multiples from the latest quarter's balance sheet and trailing-twelve-month flows."""
    quarters = statements.get("quarterly") or []
    if not quarters:
        return {"status": "no_statements", "as_of": as_of.isoformat()}
    latest = quarters[0]
    values = latest["values"]
    ttm = latest.get("ttm")
    out: dict[str, Any] = {
        "as_of": as_of.isoformat(),
        "statement_period_end": latest["end"],
        "statement_known_at": latest["known_at"],
        "ttm_available": ttm is not None,
        "basis": {"ttm_flows": "trailing four quarters", "balances": "latest quarter end"},
    }
    if price is None:
        out["status"] = "price_required"
        out["message"] = "No raw close is stored for this CIK's asset at as_of."
        return out

    price_date: date = price["price_date"]
    shares = values.get("shares_outstanding")
    market_cap = price["close"] * shares if shares is not None else None
    net_debt = values.get("net_debt")
    ev = market_cap + net_debt if market_cap is not None and net_debt is not None else None
    flows = ttm or {}
    out.update(
        {
            "status": "ok",
            "price": {
                "close": price["close"],
                "price_date": price_date.isoformat(),
                "source_code": price["source_code"],
                "age_days": (as_of.date() - price_date).days,
            },
            "shares_outstanding": shares,
            "market_cap": market_cap,
            "net_debt": net_debt,
            "enterprise_value": ev,
            "multiples": {
                "pe_ttm": _div(market_cap, flows.get("net_income")),
                "price_to_sales_ttm": _div(market_cap, flows.get("revenue")),
                "ev_to_ebit_ttm": _div(ev, flows.get("operating_income")),
                "ev_to_fcf_ttm": _div(ev, flows.get("free_cash_flow")),
                "fcf_yield_ttm": _div(flows.get("free_cash_flow"), market_cap),
                "price_to_book": _div(market_cap, values.get("equity")),
            },
        }
    )
    return out
