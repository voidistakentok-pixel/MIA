"""User-supplied CSV adapters: parsing rules and fetch behaviour (no network, no database)."""

import hashlib
import re
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from mia.config import Settings
from mia.ingestion.base import FetchOptions
from mia.ingestion.http import IngestionError
from mia.ingestion.sources.manual import ManualCorporateActions, ManualIndexMembership
from mia.ingestion.types import ParseContext, StoredPayload

INGESTED = datetime(2026, 1, 2, tzinfo=UTC)
ACTIONS_CSV = """symbol,action_type,ex_date,record_date,pay_date,ratio,cash_amount,currency
aapl,split,2020-08-31,2020-08-31,2020-09-03,4,,
MSFT,cash_dividend,2024-02-15,2024-02-15,2024-03-14,,0.75,usd
XYZ,delisting,2024-06-01,,,,,
"""
MEMBERSHIP_CSV = """index_symbol,member_symbol,member_from,member_to
spx,aapl,2000-01-01,
SPX,OLDCO,1990-01-01,2019-12-31
"""


def _payload(body: str, url: str = "file:///tmp/input.csv") -> StoredPayload:
    raw = body.encode()
    return StoredPayload(
        sha256=hashlib.sha256(raw).hexdigest(),
        url=url,
        content_type="text/csv",
        body=raw,
        meta={"filename": "input.csv"},
    )


def _ctx() -> ParseContext:
    return ParseContext(ingested_at=INGESTED)


def _actions(body: str):
    return ManualCorporateActions(Settings()).parse([_payload(body)], _ctx())


def _memberships(body: str):
    return ManualIndexMembership(Settings()).parse([_payload(body)], _ctx())


def test_actions_parse_and_normalise():
    result = _actions(ACTIONS_CSV)
    split, dividend, delisting = result.actions
    assert split.symbol == "AAPL"
    assert split.ratio == Decimal("4") and split.cash_amount is None
    assert split.ex_date == date(2020, 8, 31) and split.pay_date == date(2020, 9, 3)
    assert dividend.cash_amount == Decimal("0.75") and dividend.currency == "USD"
    assert dividend.ratio is None
    assert delisting.action_type == "delisting" and delisting.record_date is None
    # Known from ingestion time, never from a date in the file.
    assert all(a.first_available == INGESTED for a in result.actions)


@pytest.mark.parametrize(
    "row, message",
    [
        ("AAPL,reverse_split,2020-01-01,,,,,", "action_type must be one of"),
        ("AAPL,split,2020-01-01,,,,,", "split needs ratio > 0"),
        ("AAPL,split,2020-01-01,,,0,,", "split needs ratio > 0"),
        ("AAPL,cash_dividend,2020-01-01,,,1,0.5,", "cash_dividend needs cash_amount"),
        ("AAPL,delisting,2020-01-01,,,2,,", "takes no ratio or cash_amount"),
        ("AAPL,split,01/02/2020,,,2,,", "ex_date must be YYYY-MM-DD"),
        ("AAPL,split,2020-01-01,,,two,,", "ratio is not a number"),
        ("AAPL,split,2020-01-01,,,NaN,,", "must be finite"),
        (",split,2020-01-01,,,2,,", "symbol is empty"),
    ],
)
def test_bad_action_rows_fail_the_run_with_line_number(row, message):
    body = "symbol,action_type,ex_date,record_date,pay_date,ratio,cash_amount,currency\n" + row
    with pytest.raises(IngestionError, match=rf"line 2: .*{re.escape(message)}"):
        _actions(body)


def test_missing_column_is_reported():
    with pytest.raises(IngestionError, match="missing column"):
        _actions("symbol,action_type\nAAPL,split\n")


def test_memberships_parse_open_and_closed_intervals():
    result = _memberships(MEMBERSHIP_CSV)
    open_ended, closed = result.memberships
    assert open_ended.index_symbol == "SPX" and open_ended.member_symbol == "AAPL"
    assert open_ended.member_to is None
    assert closed.member_to == date(2019, 12, 31)
    assert all(m.first_available == INGESTED for m in result.memberships)


@pytest.mark.parametrize(
    "row, message",
    [
        ("SPX,SPX,2000-01-01,", "cannot be its own member"),
        ("SPX,AAPL,2020-01-01,2019-01-01", "member_to is before member_from"),
        ("SPX,,2000-01-01,", "are required"),
        ("SPX,AAPL,2000/01/01,", "member_from must be YYYY-MM-DD"),
    ],
)
def test_bad_membership_rows_fail_the_run(row, message):
    body = "index_symbol,member_symbol,member_from,member_to\n" + row
    with pytest.raises(IngestionError, match=message):
        _memberships(body)


async def test_fetch_requires_a_file_and_reads_raw_bytes(tmp_path):
    adapter = ManualCorporateActions(Settings())
    options = FetchOptions(date(2020, 1, 1), date(2024, 1, 1))
    with pytest.raises(IngestionError, match="pass --targets"):
        await adapter.fetch(None, options)
    with pytest.raises(IngestionError, match="not a file"):
        await adapter.fetch(None, FetchOptions(options.start, options.end, (str(tmp_path),)))

    path = tmp_path / "actions.csv"
    path.write_bytes(ACTIONS_CSV.encode())
    [payload] = await adapter.fetch(None, FetchOptions(options.start, options.end, (str(path),)))
    assert payload.body == ACTIONS_CSV.encode()
    assert payload.url.startswith("file://") and payload.url.endswith("actions.csv")
    assert payload.meta == {"filename": "actions.csv"}


def test_manual_adapters_are_registered_and_unlicensed_by_default():
    from mia.ingestion.base import registry

    for code in ("MANUAL_ACTIONS", "MANUAL_MEMBERSHIP"):
        cls = registry.get(code)
        assert cls.license_status == "unknown"
        assert cls.required_settings == ()
        assert cls(Settings()).availability().available
