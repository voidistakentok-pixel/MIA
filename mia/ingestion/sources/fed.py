"""Federal Reserve public calendars (no key, no terms restriction on the public HTML pages).

Two adapters:

* ``FED_PRESS`` reads the yearly press-release list (``/newsevents/pressreleases/YYYY-press.htm``).
  Each release is a day-precision event. The list gives only the day, so a release is treated as
  known from the start of the next day (UTC), which is after any release time that day.
* ``FED_FOMC`` reads the FOMC meeting calendar. A meeting is a day-precision event on its decision
  day, taken from the statement link. The calendar is published ahead of time, so a meeting is
  known from the run that first saw it, never earlier.

The pages are parsed with fixed patterns. Each parser checks that every row it can see was
understood, and raises if the markup changed, rather than returning a silently short result.
"""

from __future__ import annotations

import html
import re
from datetime import UTC, date, datetime, time, timedelta
from typing import ClassVar

from mia.ingestion.base import FetchOptions, SourceAdapter, registry
from mia.ingestion.http import HttpFetcher, IngestionError
from mia.ingestion.types import (
    EventRecord,
    FetchedPayload,
    ParseContext,
    ParseResult,
    StoredPayload,
)

SITE = "https://www.federalreserve.gov"
PRESS_URL = SITE + "/newsevents/pressreleases/{year}-press.htm"
FOMC_CALENDAR_URL = SITE + "/monetarypolicy/fomccalendars.htm"

_PRESS_ROW = re.compile(
    r'<div class="col-xs-3 col-md-2 eventlist__time">\s*'
    r"<time>(\d{1,2}/\d{1,2}/\d{4})</time>\s*</div>\s*"
    r'<div class="col-xs-9 col-md-10 eventlist__event">(.*?)</div>\s*</div>',
    re.DOTALL,
)
_PRESS_LINK = re.compile(r'<a href="([^"]+)"[^>]*>\s*<em>(.*?)</em>', re.DOTALL)
_PRESS_CATEGORY = re.compile(
    r"<p class='eventlist__press'>\s*<em>\s*<strong>(.*?)</strong>", re.DOTALL
)
_MEETING_DATE = re.compile(r'<div class="fomc-meeting__date[^"]*">([^<]*)</div>')
_MEETING_MONTH = re.compile(r'<div class="[^"]*fomc-meeting__month[^"]*"><strong>([^<]*)</strong>')
_STATEMENT = re.compile(r"/newsevents/pressreleases/monetary(\d{8})a\.htm")
_CALENDAR_TOKEN = re.compile(
    r'<h4><a id="\d+">(\d{4}) FOMC Meetings</a></h4>|(class="[^"]*row fomc-meeting")'
)


def _strip(raw: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw)).split())


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time(0), tzinfo=UTC)


def _year_targets(options: FetchOptions) -> tuple[str, ...]:
    return tuple(str(y) for y in range(options.start.year, options.end.year + 1))


@registry.register
class FedPressReleases(SourceAdapter):
    code: ClassVar[str] = "FED_PRESS"
    name: ClassVar[str] = "Federal Reserve press releases and announcements (yearly list)"
    base_url: ClassVar[str] = SITE
    license_notes: ClassVar[str] = (
        "U.S. Government publication of the Board of Governors of the Federal Reserve System."
    )
    license_status: ClassVar[str] = "public_domain"

    def targets_for(self, options: FetchOptions) -> tuple[str, ...]:
        return options.targets or _year_targets(options)

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        payloads: list[FetchedPayload] = []
        for year in self.targets_for(options):
            if not (year.isdigit() and len(year) == 4):
                raise IngestionError(f"invalid press-release year: {year!r}")
            resp = await http.get(PRESS_URL.format(year=year))
            payloads.append(
                FetchedPayload(
                    url=resp.url,
                    content_type=resp.content_type,
                    body=resp.body,
                    meta={"year": year},
                )
            )
        return payloads

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        seen: set[str] = set()
        for payload in payloads:
            text = payload.body.decode("utf-8", errors="replace")
            rows = list(_PRESS_ROW.finditer(text))
            if len(rows) != text.count('class="col-xs-3 col-md-2 eventlist__time"'):
                raise IngestionError(f"unrecognised press-release row layout: {payload.url}")
            for match in rows:
                event = _press_event(match)
                if event is None:
                    result.skip("press release without link")
                    continue
                if event.external_id in seen:
                    continue
                seen.add(event.external_id)
                result.events.append(event)
        result.events.sort(key=lambda e: (e.occurred_at, e.external_id))
        return result


def _press_event(match: re.Match[str]) -> EventRecord | None:
    day = datetime.strptime(match.group(1), "%m/%d/%Y").date()
    body = match.group(2)
    link = _PRESS_LINK.search(body)
    if link is None:
        return None
    href = html.unescape(link.group(1))
    title = _strip(link.group(2))
    category_match = _PRESS_CATEGORY.search(body)
    category = _strip(category_match.group(1)) if category_match else None
    path = href.rsplit("/", 1)[-1]
    occurred = _day_start(day)
    return EventRecord(
        external_id=f"press:{path}",
        event_type="fed_press_release",
        status="confirmed",
        time_precision="day",
        occurred_at=occurred,
        title=title,
        first_available=occurred + timedelta(days=1),
        url=_absolute(href),
        category=category,
    )


def _absolute(href: str) -> str:
    return SITE + href if href.startswith("/") else href


@registry.register
class FedFomcCalendar(SourceAdapter):
    code: ClassVar[str] = "FED_FOMC"
    name: ClassVar[str] = "Federal Reserve FOMC meeting calendar"
    base_url: ClassVar[str] = SITE
    license_notes: ClassVar[str] = (
        "U.S. Government publication of the Board of Governors of the Federal Reserve System."
    )
    license_status: ClassVar[str] = "public_domain"

    async def fetch(self, http: HttpFetcher, options: FetchOptions) -> list[FetchedPayload]:
        resp = await http.get(FOMC_CALENDAR_URL)
        return [
            FetchedPayload(
                url=resp.url,
                content_type=resp.content_type,
                body=resp.body,
                meta={},
            )
        ]

    def parse(self, payloads: list[StoredPayload], ctx: ParseContext) -> ParseResult:
        result = ParseResult()
        seen: set[str] = set()
        for payload in payloads:
            text = payload.body.decode("utf-8", errors="replace")
            rows = _meeting_rows(text)
            if len(rows) != text.count('class="fomc-meeting__date'):
                raise IngestionError(f"unrecognised FOMC calendar layout: {payload.url}")
            for year, section in rows:
                event = _meeting_event(section, year, ctx)
                if event is None:
                    result.skip("FOMC meeting without a usable date")
                    continue
                if event.external_id in seen:
                    continue
                seen.add(event.external_id)
                result.events.append(event)
        result.events.sort(key=lambda e: (e.occurred_at, e.external_id))
        return result


def _meeting_rows(text: str) -> list[tuple[int, str]]:
    """Return ``(year, row_html)`` for each meeting row, in page order.

    The year comes from the ``YYYY FOMC Meetings`` heading above the row.
    """
    rows: list[tuple[int, str]] = []
    year: int | None = None
    marks = list(_CALENDAR_TOKEN.finditer(text))
    for i, mark in enumerate(marks):
        if mark.group(1):
            year = int(mark.group(1))
            continue
        if year is None:
            raise IngestionError("FOMC meeting row before any year heading")
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        rows.append((year, text[mark.end() : end]))
    return rows


def _meeting_event(section: str, year: int, ctx: ParseContext) -> EventRecord | None:
    date_match = _MEETING_DATE.search(section)
    month_match = _MEETING_MONTH.search(section)
    days_text = _strip(date_match.group(1)) if date_match else ""
    month = _strip(month_match.group(1)) if month_match else ""
    notation_vote = "notation vote" in days_text.lower()
    summary = "*" in days_text
    meeting_days = re.sub(r"\s*\(notation vote\)\s*|\*", "", days_text).strip()
    statement = _STATEMENT.search(section)
    if statement is not None:
        day = datetime.strptime(statement.group(1), "%Y%m%d").date()
        url = SITE + statement.group(0)
    else:
        # Upcoming meeting: no statement yet. Date it from the month cell (first month of a
        # merged cell such as "Apr/May") and the first day of the range.
        first_day = re.match(r"\d{1,2}", meeting_days)
        first_month = re.match(r"[A-Za-z]{3}", month)
        if first_day is None or first_month is None:
            return None
        try:
            day = date(
                year, datetime.strptime(first_month.group(0), "%b").month, int(first_day.group(0))
            )
        except ValueError:
            return None
        url = FOMC_CALENDAR_URL
    label = f"{month} {meeting_days}, {day.year}" if month and meeting_days else f"{day:%Y-%m-%d}"
    return EventRecord(
        external_id=f"fomc:{day:%Y%m%d}",
        event_type="fomc_meeting",
        status="confirmed",
        time_precision="day",
        occurred_at=_day_start(day),
        title=f"FOMC meeting: {label}",
        # The calendar is published in advance. It is known from the run that first saw it.
        first_available=ctx.ingested_at,
        url=url,
        attributes={
            "meeting_days": meeting_days,
            "notation_vote": notation_vote,
            "summary_of_economic_projections": summary,
        },
    )
