"""Load stored macroeconomic observation versions (FRED, BLS, Treasury). Read-only.

SEC facts and CFTC positioning share the economic tables but are not macro series, so they are
excluded here. Every version is returned, not only the newest, so revisions stay visible to the
analysis. Filtering by ``first_available`` keeps the result point-in-time.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import polars as pl
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

MACRO_SOURCES = ("FRED_CSV", "BLS", "UST")

FRAME_SCHEMA = {
    "code": pl.Utf8,
    "name": pl.Utf8,
    "source_code": pl.Utf8,
    "unit": pl.Utf8,
    "frequency": pl.Utf8,
    "obs_date": pl.Date,
    "value": pl.Float64,
    "first_available": pl.Datetime("us", "UTC"),
    "vintage": pl.Utf8,
    "revision_observed": pl.Boolean,
}


async def load_macro_versions(
    session: AsyncSession, as_of: datetime, codes: Sequence[str] | None = None
) -> pl.DataFrame:
    """Every stored version of every macro observation public at ``as_of``."""
    sql = """
        SELECT s.code, s.name, s.source_code, s.unit, s.frequency, o.obs_date, o.value,
               o.first_available, o.vintage, o.revision_observed
        FROM economic_observations o
        JOIN economic_series s ON s.id = o.series_id
        WHERE s.source_code = ANY(:sources) AND o.first_available <= :as_of
    """
    params: dict[str, object] = {"sources": list(MACRO_SOURCES), "as_of": as_of}
    if codes:
        sql += " AND s.code = ANY(:codes)"
        params["codes"] = list(codes)
    rows = (await session.execute(text(sql), params)).mappings().all()
    records = [
        {**dict(r), "value": float(r["value"]), "revision_observed": bool(r["revision_observed"])}
        for r in rows
    ]
    return pl.DataFrame(records, schema=FRAME_SCHEMA)
