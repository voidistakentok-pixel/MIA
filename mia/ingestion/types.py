"""Plain data types shared by adapters, parsers, the writer and the runner."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from mia.bitemporal import AvailabilityRule


@dataclass(frozen=True)
class SeriesDef:
    """Definition of one time series. ``code`` is globally unique, e.g. ``FRED.DGS10``."""

    code: str
    source_code: str
    source_series_id: str
    name: str
    unit: str
    frequency: str  # D, W, M, Q, A, or I (irregular / point-in-time facts)
    availability_rule: AvailabilityRule
    lag_days: int = 0
    description: str | None = None


@dataclass(frozen=True)
class Observation:
    """One value of one series, as it was first known.

    ``vintage`` is the publication date reported by the source when it exists (ALFRED).
    ``revision_observed`` marks values that changed relative to an earlier fetch when the source
    gives no vintage, so their availability is only known as the time we first saw them.
    """

    series_code: str
    obs_date: date
    value: Decimal
    first_available: datetime
    vintage: date | None = None
    revision_observed: bool = False


@dataclass(frozen=True)
class FetchedPayload:
    """Raw response body plus the request metadata needed to re-parse it later."""

    url: str
    content_type: str
    body: bytes
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StoredPayload:
    """A raw payload read back from the raw store during replay."""

    sha256: str
    url: str
    content_type: str
    body: bytes
    meta: dict[str, Any]


@dataclass(frozen=True)
class AssetRecord:
    """Reference data for one listing. ``identifiers`` maps id_type (cik, isin, ...) to value."""

    symbol: str
    asset_class: str  # equity, etf or index
    name: str
    currency: str | None = None
    status: str = "unknown"
    listed_on: date | None = None
    delisted_on: date | None = None
    identifiers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PriceBar:
    """One daily OHLCV bar. ``first_available`` is when the bar is known without a restatement."""

    symbol: str
    price_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None
    first_available: datetime
    vwap: Decimal | None = None
    trade_count: int | None = None
    adjustment: str = "raw"


@dataclass(frozen=True)
class ActionRecord:
    """A corporate action. ``ratio`` is new shares per old share for splits; ``cash_amount`` is
    the gross dividend per share for cash dividends."""

    symbol: str
    action_type: str
    ex_date: date
    first_available: datetime
    record_date: date | None = None
    pay_date: date | None = None
    ratio: Decimal | None = None
    cash_amount: Decimal | None = None
    currency: str | None = None


@dataclass(frozen=True)
class MembershipRecord:
    """``member_symbol`` is in ``index_symbol`` from ``member_from`` to ``member_to`` inclusive."""

    index_symbol: str
    member_symbol: str
    member_from: date
    first_available: datetime
    member_to: date | None = None


@dataclass(frozen=True)
class EventRecord:
    """A dated event: a scheduled meeting, a published release, a filing or an expected report.

    ``external_id`` identifies the event within its source, so a changed event is a new version
    of the same event. ``occurred_at`` is UTC; day-precision events sit at 00:00 UTC of their day.
    ``status`` is ``confirmed`` (the source states it) or ``estimated`` (derived by a rule).
    ``cik`` is a ten-digit SEC CIK when the event belongs to a company.
    """

    external_id: str
    event_type: str
    status: str
    time_precision: str  # instant or day
    occurred_at: datetime
    title: str
    first_available: datetime
    url: str | None = None
    category: str | None = None
    cik: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParseResult:
    series: list[SeriesDef] = field(default_factory=list)
    observations: list[Observation] = field(default_factory=list)
    assets: list[AssetRecord] = field(default_factory=list)
    prices: list[PriceBar] = field(default_factory=list)
    actions: list[ActionRecord] = field(default_factory=list)
    memberships: list[MembershipRecord] = field(default_factory=list)
    events: list[EventRecord] = field(default_factory=list)
    # Rows the parser could not use, with the reason (e.g. a source's "missing value" marker).
    skipped: dict[str, int] = field(default_factory=dict)

    def skip(self, reason: str, count: int = 1) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + count

    @property
    def row_count(self) -> int:
        return (
            len(self.observations)
            + len(self.prices)
            + len(self.actions)
            + len(self.memberships)
            + len(self.assets)
            + len(self.events)
        )


@dataclass(frozen=True)
class ParseContext:
    """Inputs that parsing may depend on. ``ingested_at`` is the original run start time, so
    replaying a run reproduces its ``first_seen`` times exactly."""

    ingested_at: datetime
