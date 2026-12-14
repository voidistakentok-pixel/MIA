from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from mia.research.per_asset import _event_dates

NY = ZoneInfo("America/New_York")


def test_fomc_event_dates_use_the_utc_decision_day():
    # Stored as midnight UTC on the decision day, which reads as the evening before in New York.
    stored = datetime(2026, 1, 28, 0, 0, tzinfo=UTC).astimezone(NY)
    assert _event_dates([(stored,)], date(2026, 12, 11)) == [date(2026, 1, 28)]


def test_fomc_event_dates_after_the_last_bar_are_dropped():
    late = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
    assert _event_dates([(late,)], date(2026, 12, 11)) == [date(2026, 12, 9)]
    assert _event_dates([(late,)], date(2026, 12, 8)) == []
