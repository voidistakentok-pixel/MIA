"""Load research inputs from PostgreSQL with explicit provenance.

Two economic modes exist and every output says which one was used:

* ``point_in_time``: the newest version of each observation known at ``as_of``. Use this for
  any claim about what a decision could have seen.
* ``latest_vintage``: the newest version of each observation regardless of when it became
  known. Analysis only; it can contain revisions that were not available at the time.

Each panel carries a SHA-256 over its CSV serialisation so a result can be traced to the exact
inputs that produced it.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal

import polars as pl
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from mia.db.models import Asset, MarketPrice
from mia.market.adjust import adjust_bars, newest_known
from mia.market.queries import load_actions, load_raw_bars, utc

Mode = Literal["point_in_time", "latest_vintage"]


def frame_hash(frame: pl.DataFrame) -> str:
    return hashlib.sha256(frame.write_csv().encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Panel:
    frame: pl.DataFrame
    provenance: dict[str, Any] = field(default_factory=dict)


async def load_economic_panel(
    session: AsyncSession,
    codes: list[str],
    *,
    mode: Mode,
    as_of: datetime | None = None,
    start: date | None = None,
    end: date | None = None,
) -> Panel:
    """Wide panel: one row per ``obs_date``, one column per series code (null where absent)."""
    if mode == "point_in_time" and as_of is None:
        raise ValueError("point_in_time mode requires as_of")
    rows = (
        (
            await session.execute(
                text(
                    """
                SELECT s.code, s.source_code, s.frequency, s.availability_rule,
                       o.obs_date, o.value, o.first_available, o.vintage
                FROM economic_observations o
                JOIN economic_series s ON s.id = o.series_id
                WHERE s.code = ANY(:codes)
                """
                ),
                {"codes": codes},
            )
        )
        .mappings()
        .all()
    )
    long = pl.DataFrame(
        [dict(r) for r in rows],
        schema={
            "code": pl.Utf8,
            "source_code": pl.Utf8,
            "frequency": pl.Utf8,
            "availability_rule": pl.Utf8,
            "obs_date": pl.Date,
            "value": pl.Float64,
            "first_available": pl.Datetime(time_zone="UTC"),
            "vintage": pl.Date,
        },
        orient="row",
    )
    known_codes = set(long["code"].unique().to_list()) if long.height else set()
    missing = [c for c in codes if c not in known_codes]
    if mode == "point_in_time":
        long = newest_known(long, key=["code", "obs_date"], as_of=utc(as_of))
    else:
        long = newest_known(long, key=["code", "obs_date"], as_of=None)
    if start is not None:
        long = long.filter(pl.col("obs_date") >= start)
    if end is not None:
        long = long.filter(pl.col("obs_date") <= end)
    wide = (
        long.pivot(on="code", index="obs_date", values="value", aggregate_function="first").sort(
            "obs_date"
        )
        if long.height
        else pl.DataFrame({"obs_date": []}, schema={"obs_date": pl.Date})
    )
    # Requested codes with no observations are present as null columns, as documented above.
    absent = [c for c in codes if c not in wide.columns]
    if absent:
        wide = wide.with_columns([pl.lit(None, dtype=pl.Float64).alias(c) for c in absent])
    per_series = {
        row["code"]: {
            "source_code": row["source_code"],
            "frequency": row["frequency"],
            "availability_rule": row["availability_rule"],
            "observations": int(row["n"]),
            "first_obs_date": row["first_obs"].isoformat(),
            "last_obs_date": row["last_obs"].isoformat(),
        }
        for row in (
            long.group_by(["code", "source_code", "frequency", "availability_rule"])
            .agg(
                pl.len().alias("n"),
                pl.col("obs_date").min().alias("first_obs"),
                pl.col("obs_date").max().alias("last_obs"),
            )
            .iter_rows(named=True)
        )
    }
    provenance = {
        "mode": mode,
        "as_of": as_of.isoformat() if as_of else None,
        "requested_codes": codes,
        "missing_codes": missing,
        "series": per_series,
        "data_hash": frame_hash(wide),
    }
    return Panel(wide, provenance)


async def load_adjusted_bars(
    session: AsyncSession,
    asset_id: uuid.UUID,
    *,
    source: str,
    as_of: datetime,
) -> Panel:
    """Adjusted daily bars for one listing and source, as known at ``as_of``."""
    raw = await load_raw_bars(session, asset_id, as_of, source)
    actions = await load_actions(session, asset_id, as_of)
    adjusted = adjust_bars(raw, actions, as_of) if raw.height else raw
    provenance = {
        "asset_id": str(asset_id),
        "source": source,
        "as_of": as_of.isoformat(),
        "bars": int(adjusted.height),
        "actions": int(actions.height),
        "data_hash": frame_hash(adjusted) if adjusted.height else None,
    }
    return Panel(adjusted, provenance)


async def load_equity_closes(
    session: AsyncSession, symbols: tuple[str, ...], *, source: str, as_of: datetime
) -> Panel:
    """Wide panel of split-adjusted closes, one column per symbol, joined on ``obs_date``.

    Raw closes are not used: a split appears as a one-day price drop in them.
    """
    listings = (
        await session.execute(
            select(Asset.symbol, Asset.id)
            .join(MarketPrice, MarketPrice.asset_id == Asset.id)
            .where(
                Asset.symbol.in_([s.upper() for s in symbols]),
                MarketPrice.source_code == source,
                MarketPrice.adjustment == "raw",
            )
            .group_by(Asset.symbol, Asset.id)
        )
    ).all()
    wide = pl.DataFrame({"obs_date": []}, schema={"obs_date": pl.Date})
    provenance: dict[str, Any] = {}
    for symbol, asset_id in sorted(listings, key=lambda r: r[0]):
        panel = await load_adjusted_bars(session, asset_id, source=source, as_of=as_of)
        provenance[symbol] = panel.provenance
        if not panel.frame.height:
            continue
        column = panel.frame.select(
            pl.col("price_date").alias("obs_date"),
            pl.col("adj_close").alias(f"EQUITY.{symbol.upper()}.ADJ_CLOSE"),
        )
        wide = wide.join(column, on="obs_date", how="full", coalesce=True)
    return Panel(
        wide.sort("obs_date"),
        {"source": source, "as_of": as_of.isoformat(), "listings": provenance},
    )
