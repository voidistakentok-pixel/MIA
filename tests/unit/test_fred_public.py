"""FRED public CSV parser: inline CSV, no network."""

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from mia.config import Settings
from mia.ingestion.http import IngestionError
from mia.ingestion.sources.fred_public import FredPublic
from mia.ingestion.types import ParseContext, StoredPayload

INGESTED_AT = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
BODY = b"observation_date,VIXCLS\n2024-01-02,12.4\n2024-01-03,.\n2024-01-04,13.1\n"


def _payload(body: bytes, series_id: str) -> StoredPayload:
    return StoredPayload(
        sha256=hashlib.sha256(body).hexdigest(),
        url="https://fred.stlouisfed.org/graph/fredgraph.csv",
        content_type="text/csv",
        body=body,
        meta={"series_id": series_id},
    )


def test_parses_values_skips_missing_and_assumes_one_day_lag():
    result = FredPublic(Settings()).parse(
        [_payload(BODY, "VIXCLS")], ParseContext(ingested_at=INGESTED_AT)
    )
    assert [s.code for s in result.series] == ["FRED.VIXCLS"]
    assert result.series[0].availability_rule == "assumed_lag"
    assert result.series[0].lag_days == 1
    obs = {o.obs_date: o for o in result.observations}
    assert set(obs) == {date(2024, 1, 2), date(2024, 1, 4)}
    assert obs[date(2024, 1, 2)].value == Decimal("12.4")
    assert result.skipped.get("missing value marker '.'") == 1
    # Source-side publication time is assumed (observation date + 1). The writer later stores
    # max(this, ingested_at), so a value is never treated as known before it was ingested.
    assert obs[date(2024, 1, 2)].first_available == datetime(2024, 1, 3, tzinfo=UTC)


def test_rejects_unknown_series_and_bad_header():
    ctx = ParseContext(ingested_at=INGESTED_AT)
    with pytest.raises(IngestionError):
        FredPublic(Settings()).parse([_payload(BODY, "NOT_A_SERIES")], ctx)
    with pytest.raises(IngestionError):
        FredPublic(Settings()).parse([_payload(b"date,x\n2024-01-02,1\n", "VIXCLS")], ctx)
