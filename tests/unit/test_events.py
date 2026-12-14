"""Event adapter tests against the trimmed recorded fixtures (no network)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from mia.config import Settings
from mia.ingestion.sources.fed import FedFomcCalendar, FedPressReleases
from mia.ingestion.sources.sec_events import SecCurrentReports
from mia.ingestion.types import ParseContext
from tests.unit.test_ingestion_parsers import _payload

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
INGESTED_AT = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
CTX = ParseContext(ingested_at=INGESTED_AT)


def test_fed_press_fixture_rows():
    body = (FIXTURES / "fed" / "press_2025_trim.htm").read_bytes()
    url = "https://www.federalreserve.gov/newsevents/pressreleases/2025-press.htm"
    result = FedPressReleases(Settings()).parse([_payload(body, url, "text/html")], CTX)
    assert len(result.events) == 7
    first = result.events[0]
    assert first.event_type == "fed_press_release"
    assert first.status == "confirmed"
    assert first.time_precision == "day"
    assert first.occurred_at.tzinfo is not None
    assert first.first_available == first.occurred_at + timedelta(days=1)
    assert first.external_id.startswith("press:")
    assert first.title
    assert len({e.external_id for e in result.events}) == 7


def test_fomc_calendar_fixture_meetings():
    body = (FIXTURES / "fed" / "fomc_calendar_trim.htm").read_bytes()
    url = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
    result = FedFomcCalendar(Settings()).parse([_payload(body, url, "text/html")], CTX)
    assert len(result.events) == 4
    for event in result.events:
        assert event.event_type == "fomc_meeting"
        assert event.status == "confirmed"
        assert event.first_available == INGESTED_AT
        assert event.external_id.startswith("fomc:")


def test_fomc_upcoming_meetings_are_dated_from_calendar_rows():
    # Upcoming meetings have no statement link yet. The year comes from the heading above the
    # row, and a merged month cell ("Apr/May") starts in its first month.
    body = (
        b'<h4><a id="1">2026 FOMC Meetings</a></h4>\n'
        b'<div class="row fomc-meeting">\n'
        b'<div class="fomc-meeting__month col-xs-5"><strong>Apr/May</strong></div>\n'
        b'<div class="fomc-meeting__date col-xs-4">30-1</div>\n'
        b"</div>\n"
        b'<h4><a id="2">2027 FOMC Meetings</a></h4>\n'
        b'<div class="row fomc-meeting">\n'
        b'<div class="fomc-meeting__month col-xs-5"><strong>January</strong></div>\n'
        b'<div class="fomc-meeting__date col-xs-4">26-27*</div>\n'
        b"</div>\n"
    )
    url = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
    result = FedFomcCalendar(Settings()).parse([_payload(body, url, "text/html")], CTX)
    by_id = {e.external_id: e for e in result.events}
    assert set(by_id) == {"fomc:20260430", "fomc:20270126"}
    april = by_id["fomc:20260430"]
    assert april.title == "FOMC meeting: Apr/May 30-1, 2026"
    assert april.url == url
    assert april.status == "confirmed"
    assert april.attributes["summary_of_economic_projections"] is False
    assert by_id["fomc:20270126"].attributes["summary_of_economic_projections"] is True


def test_sec_8k_index_and_overflow_fixtures():
    index = (FIXTURES / "sec" / "submissions_index_aapl_trim.json").read_bytes()
    overflow = (FIXTURES / "sec" / "submissions_overflow_aapl_trim.json").read_bytes()
    base = "https://data.sec.gov/submissions/"
    payloads = [
        _payload(index, base + "CIK0000320193.json", "application/json", cik=320193),
        _payload(
            overflow,
            base + "CIK0000320193-submissions-001.json",
            "application/json",
            cik=320193,
        ),
    ]
    result = SecCurrentReports(Settings()).parse(payloads, CTX)
    filed = [e for e in result.events if e.external_id.startswith("8-K:")]
    # 8 filings from the index (8-K and 8-K/A only; the 4 form is excluded) + 6 from overflow.
    assert len(filed) == 14
    assert all(e.cik == "0000320193" for e in result.events)
    assert all(e.time_precision == "instant" for e in filed)
    earnings = [e for e in filed if e.event_type == "earnings_release"]
    assert earnings, "item 2.02 filings are typed as earnings releases"
    assert all("2.02" in e.attributes["items"] for e in earnings)
    # Item 2.02 beats 9.01 in type priority; a filing with only item 8.01 is other_8k.
    assert {e.event_type for e in filed} >= {"earnings_release", "officer_director_change"}
    assert any(e.event_type == "other_8k" for e in filed)
    assert all(e.first_available == e.occurred_at for e in filed)
    estimates = [e for e in result.events if e.status == "estimated"]
    assert len(estimates) == 1
    estimate = estimates[0]
    assert estimate.event_type == "earnings_expected"
    assert estimate.time_precision == "day"
    assert estimate.external_id == "next-earnings:0000320193"
    assert estimate.first_available == INGESTED_AT
    assert estimate.occurred_at > INGESTED_AT


def test_sec_8k_duplicate_accession_is_written_once():
    index = (FIXTURES / "sec" / "submissions_index_aapl_trim.json").read_bytes()
    base = "https://data.sec.gov/submissions/CIK0000320193.json"
    payloads = [
        _payload(index, base, "application/json", cik=320193),
        _payload(index, base, "application/json", cik=320193),
    ]
    result = SecCurrentReports(Settings()).parse(payloads, CTX)
    ids = [e.external_id for e in result.events]
    assert len(ids) == len(set(ids))
