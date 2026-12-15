"""Per-listing research on stored equity and ETF bars: technical diagnostics and FOMC event studies.

Bars are the adjusted daily series from ``load_adjusted_bars`` for the ALPACA source, as known at
run time. The event study uses FOMC decision dates from ``market_events`` (published in advance,
so known before the window) that were already available at run time. Events are never inferred
from price outcomes. Each listing is tested against SPY (market-adjusted), except SPY itself
(mean-adjusted). P-values are corrected across listings with Benjamini-Hochberg.
"""

from __future__ import annotations

import math
import uuid
from datetime import UTC, date, datetime
from typing import Any

import polars as pl
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mia.db.models import Asset, MarketEvent, MarketPrice
from mia.research.data import load_adjusted_bars
from mia.research.event_study import event_study
from mia.research.multiple_testing import benjamini_hochberg
from mia.research.technical import drawdown_table, indicators, pivot_levels, volatility_clustering

SOURCE = "ALPACA"
BENCHMARK = "SPY"
EVENT_SOURCE = "FED_FOMC"
EVENT_TYPE = "fomc_meeting"
ESTIMATION = (-60, -10)
WINDOW = (-1, 1)


def _finite(value: Any) -> float | None:
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _adjusted(bars: pl.DataFrame) -> pl.DataFrame:
    return bars.select(
        pl.col("price_date").alias("date"),
        pl.col("adj_close").alias("close"),
        pl.col("adj_high").alias("high"),
        pl.col("adj_low").alias("low"),
        pl.col("adj_volume").alias("volume"),
    ).sort("date")


def _technical(adj: pl.DataFrame, provenance: dict[str, Any]) -> dict[str, Any]:
    out, unavailable = indicators(adj)
    last = out.tail(1).row(0, named=True)
    snapshot = {k: _finite(v) for k, v in last.items() if k != "date"}
    close = float(adj["close"][-1])
    sma200 = snapshot.get("sma_200")
    return {
        "status": "computed",
        "observations": adj.height,
        "first_date": adj["date"][0].isoformat(),
        "last_date": adj["date"][-1].isoformat(),
        "as_of_indicator_date": last["date"].isoformat(),
        "last_close": close,
        "indicators": snapshot,
        "unavailable": unavailable,
        "close_vs_sma_200": (close / sma200 - 1) if sma200 else None,
        "drawdown": drawdown_table(adj),
        "volatility_clustering": volatility_clustering(adj),
        "support_resistance": pivot_levels(adj),
        "support_resistance_basis": "hindsight: pivots confirmed with later bars; descriptive only",
        "data_hash": provenance.get("data_hash"),
    }


def _returns(adj: pl.DataFrame) -> pl.DataFrame:
    return adj.select("date", pl.col("close").log().diff().alias("value")).drop_nulls()


def _event_dates(events: list[tuple[datetime]], last: date) -> list[date]:
    """FOMC decision days: the statement is dated by its UTC day, so convert before the date."""
    days = {occurred.astimezone(UTC).date() for (occurred,) in events}
    return sorted(d for d in days if d <= last)


async def _listings(session: AsyncSession) -> dict[str, uuid.UUID]:
    rows = (
        await session.execute(
            select(Asset.symbol, Asset.id)
            .join(MarketPrice, MarketPrice.asset_id == Asset.id)
            .where(MarketPrice.source_code == SOURCE, MarketPrice.adjustment == "raw")
            .distinct()
        )
    ).all()
    return {symbol: asset_id for symbol, asset_id in rows}


async def run_per_asset(
    sessions: async_sessionmaker[AsyncSession], as_of: datetime | None = None
) -> dict[str, Any]:
    """Technical diagnostics and FOMC event studies for every stored ALPACA listing."""
    as_of = as_of or datetime.now(UTC)
    async with sessions() as s:
        listings = await _listings(s)
        bars: dict[str, pl.DataFrame] = {}
        provenance: dict[str, dict[str, Any]] = {}
        for symbol, asset_id in sorted(listings.items()):
            panel = await load_adjusted_bars(s, asset_id, source=SOURCE, as_of=as_of)
            if panel.frame.height:
                bars[symbol] = _adjusted(panel.frame)
                provenance[symbol] = panel.provenance
        event_rows = (
            await s.execute(
                select(MarketEvent.occurred_at).where(
                    MarketEvent.source_code == EVENT_SOURCE,
                    MarketEvent.event_type == EVENT_TYPE,
                    MarketEvent.first_available <= as_of,
                )
            )
        ).all()

    technical: dict[str, Any] = {}
    for symbol, adj in bars.items():
        technical[symbol] = _technical(adj, provenance[symbol])

    if not bars:
        return {
            "technical": {"status": "blocked", "reason": "no ALPACA bars stored"},
            "event_study": {"status": "blocked", "reason": "no ALPACA bars stored"},
        }

    last_bar = max(adj["date"][-1] for adj in bars.values())
    events = _event_dates(event_rows, last_bar)
    bench_returns = _returns(bars[BENCHMARK]) if BENCHMARK in bars else None
    studies: dict[str, Any] = {}
    for symbol, adj in bars.items():
        benchmark = bench_returns if symbol != BENCHMARK else None
        study = event_study(
            _returns(adj),
            events,
            benchmark=benchmark,
            estimation=ESTIMATION,
            window=WINDOW,
        )
        studies[symbol] = {
            "n_events_listed": len(events),
            "n_events": study.n_events,
            "n_usable": study.n_usable,
            "model": study.model,
            "mean_car": _finite(study.mean_car),
            "t_stat": _finite(study.t_stat),
            "p_value": _finite(study.p_value),
            "placebo_mean_car": _finite(study.placebo_mean_car),
            "placebo_p_value": _finite(study.placebo_p_value),
            "placebo_n": study.placebo_n,
            "estimation": list(ESTIMATION),
            "window": list(WINDOW),
            "usable_events": [
                {"date": e.event_date.isoformat(), "car": _finite(e.car)}
                for e in study.events
                if e.usable
            ],
            "data_hash": provenance[symbol].get("data_hash"),
        }

    usable = [s for s in studies if studies[s]["p_value"] is not None]
    if usable:
        q_values = benjamini_hochberg([studies[s]["p_value"] for s in usable])
        for symbol, q in zip(usable, q_values, strict=True):
            studies[symbol]["q_value_bh"] = _finite(q)
    for symbol in studies:
        if studies[symbol]["n_usable"] < 3:
            studies[symbol]["status"] = "insufficient_events"
            studies[symbol]["reason"] = (
                f"{studies[symbol]['n_usable']} usable FOMC events; at least 3 are required"
            )
        else:
            studies[symbol]["status"] = "computed"

    return {
        "technical": {"status": "computed", "listings": technical},
        "event_study": {
            "status": "computed",
            "event_source": EVENT_SOURCE,
            "event_dates_known": [d.isoformat() for d in events],
            "benchmark": BENCHMARK,
            "multiple_testing": "Benjamini-Hochberg across listings",
            "listings": studies,
        },
    }
