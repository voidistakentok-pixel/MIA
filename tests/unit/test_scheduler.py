"""Scheduler rules that need no database: retry policy, backoff, window and eligibility."""

import uuid
from datetime import date

from mia.config import Settings
from mia.ingestion.base import FetchOptions, SourceAdapter
from mia.ingestion.runner import RunSummary
from mia.ingestion.scheduler import backoff_seconds, is_retryable, schedulable, window_for


class _Adapter(SourceAdapter):
    code = "FAKE_UNIT"
    name = "Fake"
    base_url = "https://example.invalid"

    async def fetch(self, http, options):
        return []

    def parse(self, payloads, ctx):
        raise NotImplementedError


class _NeedsKey(_Adapter):
    required_settings = ("contact_email",)


class _NeedsTargets(_Adapter):
    requires_targets = True


def _settings(tmp_path, **overrides) -> Settings:
    base = {"_env_file": None, "database_url": "postgresql+psycopg://u:p@127.0.0.1:1/none"}
    base["data_dir"] = tmp_path / "data"
    base.update(overrides)
    return Settings(**base)


def _summary(status: str, conflicts: int = 0) -> RunSummary:
    return RunSummary(
        run_id=uuid.uuid4(),
        source_code="FAKE_UNIT",
        mode="live",
        status=status,
        conflict_count=conflicts,
    )


def test_backoff_doubles_each_attempt():
    assert [backoff_seconds(60, n) for n in range(3)] == [60, 120, 240]


def test_fetch_or_parse_failure_is_retried_but_conflicts_are_not():
    assert is_retryable(_summary("failed"))
    assert not is_retryable(_summary("succeeded"))
    assert not is_retryable(_summary("failed", conflicts=1))


def test_window_covers_the_lookback_ending_today():
    options = window_for(date(2026, 1, 31), 30)
    assert options == FetchOptions(start=date(2026, 1, 1), end=date(2026, 1, 31))


def test_source_with_missing_credential_is_not_scheduled(tmp_path):
    options = FetchOptions(start=date(2026, 1, 1), end=date(2026, 1, 2))
    assert not schedulable(_NeedsKey(_settings(tmp_path, contact_email="")), options)
    assert schedulable(_NeedsKey(_settings(tmp_path, contact_email="a@b.co")), options)


def test_source_that_needs_targets_is_not_scheduled_without_them(tmp_path):
    settings = _settings(tmp_path)
    empty = FetchOptions(start=date(2026, 1, 1), end=date(2026, 1, 2))
    named = FetchOptions(start=date(2026, 1, 1), end=date(2026, 1, 2), targets=("0000320193",))
    assert not schedulable(_NeedsTargets(settings), empty)
    assert schedulable(_NeedsTargets(settings), named)


def test_plain_source_is_scheduled_with_no_targets(tmp_path):
    options = FetchOptions(start=date(2026, 1, 1), end=date(2026, 1, 2))
    assert schedulable(_Adapter(_settings(tmp_path)), options)
