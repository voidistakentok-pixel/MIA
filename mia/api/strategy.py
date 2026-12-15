"""Strategy lab: daily backtests of simple long-only rules on stored, adjusted equity bars.

Results are hypothetical. The setting is chosen on the in-sample period and the holdout is
reported separately. Nothing here places orders.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query

from mia.api.stocks import Session, _daily, _symbol
from mia.strategy.backtest import (
    COST_BPS_MAX,
    MIN_BARS,
    OOS_BOUNDS,
    OOS_DEFAULT,
    InsufficientHistory,
    run_backtest,
)
from mia.strategy.rules import RULES

router = APIRouter(prefix="/api/strategy", tags=["strategy"])

SymbolPath = Annotated[str, Path(max_length=16, description="Ticker, e.g. AAPL")]


@router.get("/rules")
async def rules() -> dict:
    """The rule catalog and the settings each rule sweeps."""
    return {
        "min_bars": MIN_BARS,
        "oos_fraction": {"default": OOS_DEFAULT, "min": OOS_BOUNDS[0], "max": OOS_BOUNDS[1]},
        "cost_bps": {"default": 5.0, "max": COST_BPS_MAX},
        "rules": [
            {
                "name": spec.name,
                "label": spec.label,
                "description": spec.description,
                "settings": list(spec.grid),
            }
            for spec in RULES.values()
        ],
    }


@router.get("/{symbol}/backtest")
async def backtest(
    symbol: SymbolPath,
    session: Session,
    rule: Annotated[str, Query(max_length=64)] = "sma_cross",
    cost_bps: Annotated[float, Query(ge=0, le=COST_BPS_MAX)] = 5.0,
    oos_fraction: Annotated[float, Query(ge=OOS_BOUNDS[0], le=OOS_BOUNDS[1])] = OOS_DEFAULT,
) -> dict:
    sym = _symbol(symbol)
    if rule not in RULES:
        raise HTTPException(422, f"unknown rule: {rule}")
    listing, source, bars = await _daily(session, sym)
    bars = bars.drop_nulls(["open", "close"])
    try:
        result = run_backtest(
            dates=[d.isoformat() for d in bars["price_date"].to_list()],
            open_=bars["open"].cast(float).to_numpy(),
            close=bars["close"].cast(float).to_numpy(),
            rule=rule,
            cost_bps=cost_bps,
            oos_fraction=oos_fraction,
        )
    except InsufficientHistory as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"symbol": sym, "name": listing.get("name"), "source": source, **result}
