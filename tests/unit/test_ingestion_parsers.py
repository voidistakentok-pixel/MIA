"""Parser tests against the recorded fixtures in tests/fixtures (no network)."""

import hashlib
import io
import json
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from mia.bitemporal import available_at
from mia.config import Settings
from mia.ingestion.http import IngestionError
from mia.ingestion.raw_store import RawStore
from mia.ingestion.sources.bls import BlsApi
from mia.ingestion.sources.cftc import CftcTff
from mia.ingestion.sources.sec import SecCompanyFacts
from mia.ingestion.sources.treasury import TreasuryYieldCurve, tenor_code
from mia.ingestion.types import ParseContext, StoredPayload
from mia.ingestion.writer import _SeriesState

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
INGESTED_AT = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
CTX = ParseContext(ingested_at=INGESTED_AT)


def _payload(body: bytes, url: str, content_type: str = "text/csv", **meta) -> StoredPayload:
    return StoredPayload(
        sha256=hashlib.sha256(body).hexdigest(),
        url=url,
        content_type=content_type,
        body=body,
        meta=meta,
    )


def _values(result, code: str) -> dict[date, Decimal]:
    return {o.obs_date: o.value for o in result.observations if o.series_code == code}


def test_tenor_codes_are_stable():
    assert tenor_code("10 Yr") == "10Y"
    assert tenor_code("1 Mo") == "1M"


def test_treasury_yield_curve_fixture():
    body = (FIXTURES / "treasury" / "yield_curve_2025.csv").read_bytes()
    result = TreasuryYieldCurve(Settings()).parse(
        [_payload(body, "https://home.treasury.gov/yield-curve-2025.csv")], CTX
    )
    ten = _values(result, "UST.YC.10Y")
    assert ten[date(2025, 12, 30)] == Decimal("4.14")
    assert ten[date(2025, 12, 31)] == Decimal("4.18")
    series = {s.code: s for s in result.series}
    assert series["UST.YC.10Y"].availability_rule == "next_day"
    obs = next(o for o in result.observations if o.obs_date == date(2025, 12, 31))
    assert obs.first_available == datetime(2026, 1, 1, tzinfo=UTC)


def test_bls_fixture_skips_missing_marker():
    body = (FIXTURES / "bls" / "timeseries_2024_2025.json").read_bytes()
    result = BlsApi(Settings()).parse(
        [_payload(body, "https://api.bls.gov/x", "application/json")], CTX
    )
    assert "missing value marker '-'" in result.skipped
    cpi = _values(result, "BLS.CPI.NSA")
    assert cpi[date(2025, 12, 1)] == Decimal("324.054")
    assert date(2025, 10, 1) not in cpi
    obs = next(o for o in result.observations if o.obs_date == date(2025, 12, 1))
    # assumed_lag: obs_date plus the configured publication lag; never before the month ended.
    assert obs.first_available > datetime(2025, 12, 31, tzinfo=UTC)


def test_cftc_fixture_is_read_from_zip_archive():
    text = (FIXTURES / "cftc" / "FinFutYY_2024_sample.txt").read_bytes()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("FinFutYY.txt", text)
    result = CftcTff(Settings()).parse(
        [_payload(buf.getvalue(), "https://www.cftc.gov/fut_fin_txt_2024.zip", "application/zip")],
        CTX,
    )
    assert result.observations, "fixture should yield CFTC observations"
    assert all(s.frequency == "W" for s in result.series)
    assert all(s.availability_rule == "assumed_lag" for s in result.series)
    assert all(o.first_available > datetime(2000, 1, 1, tzinfo=UTC) for o in result.observations)


def test_cftc_rejects_non_zip_body():
    with pytest.raises(IngestionError):
        CftcTff(Settings()).parse(
            [_payload(b"not a zip", "https://www.cftc.gov/x.zip", "application/zip")], CTX
        )


def test_sec_companyfacts_fixture():
    body = (FIXTURES / "sec" / "companyfacts_aapl_sample.json").read_bytes()
    doc = json.loads(body)
    result = SecCompanyFacts(Settings()).parse(
        [
            _payload(
                body,
                "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
                "application/json",
            )
        ],
        CTX,
    )
    assert result.observations
    codes = {s.code for s in result.series}
    assert all(code.startswith("SEC.CIK0000320193.us-gaap.") for code in codes)
    # Every stored fact must be available no earlier than its filing date.
    for obs in result.observations:
        assert obs.first_available.date() >= obs.obs_date
    assert doc["cik"] == 320193


def test_bitemporal_rules():
    seen = datetime(2026, 1, 2, 12, tzinfo=UTC)
    assert available_at(date(2025, 12, 31), rule="next_day", first_seen=seen) == datetime(
        2026, 1, 1, tzinfo=UTC
    )
    assert available_at(
        date(2025, 1, 1), rule="vintage", vintage=date(2025, 3, 5), first_seen=seen
    ) == datetime(2025, 3, 6, tzinfo=UTC)
    assert available_at(date(2025, 1, 1), rule="vintage", first_seen=seen) == seen
    assert available_at(
        date(2025, 1, 1), rule="assumed_lag", lag_days=45, first_seen=seen
    ) == datetime(2025, 2, 15, tzinfo=UTC)
    with pytest.raises(ValueError):
        available_at(date(2025, 1, 1), rule="first_seen", first_seen=datetime(2025, 1, 1))


def test_series_state_answers_point_in_time():
    state = _SeriesState()
    v1 = datetime(2025, 3, 6, tzinfo=UTC)
    v2 = datetime(2025, 4, 1, tzinfo=UTC)
    state.add(date(2025, 1, 1), v1, Decimal("1.0"))
    state.add(date(2025, 1, 1), v2, Decimal("1.5"))
    assert state.known_at(date(2025, 1, 1), datetime(2025, 3, 5, tzinfo=UTC)) is None
    assert state.known_at(date(2025, 1, 1), datetime(2025, 3, 10, tzinfo=UTC)) == (
        v1,
        Decimal("1.0"),
    )
    assert state.known_at(date(2025, 1, 1), datetime(2025, 5, 1, tzinfo=UTC)) == (
        v2,
        Decimal("1.5"),
    )


def test_raw_store_is_content_addressed_and_verifies_reads(tmp_path):
    store = RawStore(tmp_path / "raw")
    first = store.put("UST", b"abc")
    again = store.put("UST", b"abc")
    assert first.sha256 == again.sha256 == hashlib.sha256(b"abc").hexdigest()
    assert first.created and not again.created
    assert store.read("UST", first.sha256) == b"abc"
    with pytest.raises(IngestionError, match="missing"):
        store.read("UST", "0" * 64)
    first.path.write_bytes(b"tampered")
    with pytest.raises(IngestionError, match="digest mismatch"):
        store.read("UST", first.sha256)
