"""Bulk inserts stay under PostgreSQL's 65535 bind-parameter limit. No database needed."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

from sqlalchemy.dialects import postgresql

from mia.db.models import MarketPrice
from mia.ingestion.market_writer import _insert_rows

PG_BIND_LIMIT = 65_535


def _rows(count: int) -> list[dict]:
    return [
        {
            "id": i,
            "asset_id": i,
            "price_date": i,
            "adjustment": "raw",
            "open": 1.0,
            "high": 1.0,
            "low": 1.0,
            "close": 1.0,
            "volume": 1,
            "vwap": 1.0,
            "trade_count": 1,
            "source_code": "ALPACA",
            "first_available": i,
            "run_id": i,
            "ingested_at": i,
        }
        for i in range(count)
    ]


def test_wide_market_price_insert_is_split_under_parameter_limit():
    session = MagicMock()
    session.execute = AsyncMock()
    rows = _rows(20_000)

    asyncio.run(_insert_rows(session, MarketPrice, rows))

    statements = [call.args[0] for call in session.execute.await_args_list]
    assert len(statements) > 1
    bound = 0
    for stmt in statements:
        params = stmt.compile(dialect=postgresql.dialect()).params
        assert len(params) <= PG_BIND_LIMIT
        bound += len(params)
    assert bound == len(rows) * 15
