"""Daily bars are only requested once their session has closed."""

from datetime import UTC, date, datetime

from mia.ingestion.sources.alpaca import last_completed_session


def test_open_session_is_excluded_until_after_close():
    # 2026-12-14 11:25 ET (16:25 UTC): the 14th is still trading, so the 13th is the last final bar.
    assert last_completed_session(datetime(2026, 12, 14, 16, 25, tzinfo=UTC)) == date(2026, 12, 13)


def test_session_counts_as_final_after_1630_et():
    # 2026-12-14 17:00 ET (22:00 UTC)
    assert last_completed_session(datetime(2026, 12, 14, 22, 0, tzinfo=UTC)) == date(2026, 12, 14)


def test_early_morning_utc_uses_previous_new_york_date():
    # 2026-12-15 01:17 ET is 06:17 UTC on the 15th: the 14th has closed, the 15th has not.
    assert last_completed_session(datetime(2026, 12, 15, 6, 17, tzinfo=UTC)) == date(2026, 12, 14)
