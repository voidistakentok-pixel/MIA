"""Relational schema: reference data (Phase 1), ingestion (Phase 2) and market data (Phase 3).

Fundamentals, news, and bitemporal observation tables are added in later phases
(see docs/DATABASE.md). Every table here has a UUID primary key and created/updated timestamps,
except the append-only ingestion and market-data tables, which record their own timestamps.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from mia.db.base import Base, TimestampMixin
from mia.research.autonomous.statuses import HYPOTHESIS_STATUSES as HYPOTHESIS_STATUS_NAMES

ASSET_STATUSES = ("active", "delisted", "suspended", "unknown")
IDENTIFIER_TYPES = ("cik", "cusip", "isin", "sedol", "figi", "lei", "provider_symbol")
LICENSE_STATUSES = (
    "public_domain",
    "public_free_with_terms",
    "api_key_required",
    "licensed_paid",
    "unknown",
)
INTEGRATION_STATUSES = ("planned", "implemented", "disabled")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


class AssetClass(Base, TimestampMixin):
    __tablename__ = "asset_classes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(128))


class Exchange(Base, TimestampMixin):
    __tablename__ = "exchanges"
    __table_args__ = (CheckConstraint("char_length(mic) = 4", name="mic_length"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    mic: Mapped[str] = mapped_column(String(4), unique=True, comment="ISO 10383 MIC code")
    name: Mapped[str] = mapped_column(String(255))
    country_code: Mapped[str | None] = mapped_column(String(2))
    timezone: Mapped[str | None] = mapped_column(String(64))


class Asset(Base, TimestampMixin):
    __tablename__ = "assets"
    __table_args__ = (
        CheckConstraint(_in_list("status", ASSET_STATUSES), name="status"),
        CheckConstraint(
            "delisted_on IS NULL OR listed_on IS NULL OR delisted_on >= listed_on",
            name="listing_order",
        ),
        UniqueConstraint(
            "asset_class_id",
            "exchange_id",
            "symbol",
            "listed_on",
            name="uq_assets_listing",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    asset_class_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("asset_classes.id", ondelete="RESTRICT"), index=True
    )
    exchange_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("exchanges.id", ondelete="RESTRICT"), index=True
    )
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(255))
    currency: Mapped[str | None] = mapped_column(String(3), comment="ISO 4217")
    status: Mapped[str] = mapped_column(String(16), default="unknown", server_default="unknown")
    listed_on: Mapped[date | None] = mapped_column(Date)
    delisted_on: Mapped[date | None] = mapped_column(Date)

    asset_class: Mapped[AssetClass] = relationship()
    exchange: Mapped[Exchange | None] = relationship()
    identifiers: Mapped[list["AssetIdentifier"]] = relationship(back_populates="asset")


class DataSourceRegistry(Base, TimestampMixin):
    __tablename__ = "data_source_registry"
    __table_args__ = (
        CheckConstraint(_in_list("license_status", LICENSE_STATUSES), name="license_status"),
        CheckConstraint(
            _in_list("integration_status", INTEGRATION_STATUSES), name="integration_status"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    base_url: Mapped[str | None] = mapped_column(String(512))
    license_status: Mapped[str] = mapped_column(String(32))
    license_notes: Mapped[str | None] = mapped_column(Text)
    rate_limit_notes: Mapped[str | None] = mapped_column(Text)
    integration_status: Mapped[str] = mapped_column(
        String(16), default="planned", server_default="planned"
    )


class AssetIdentifier(Base, TimestampMixin):
    __tablename__ = "asset_identifiers"
    __table_args__ = (
        CheckConstraint(_in_list("id_type", IDENTIFIER_TYPES), name="id_type"),
        CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
            name="validity_order",
        ),
        UniqueConstraint(
            "id_type",
            "id_value",
            "asset_id",
            "valid_from",
            name="uq_asset_identifiers_identifier",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("assets.id", ondelete="RESTRICT"), index=True
    )
    id_type: Mapped[str] = mapped_column(String(32))
    id_value: Mapped[str] = mapped_column(String(128), index=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("data_source_registry.id", ondelete="RESTRICT")
    )
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)

    asset: Mapped[Asset] = relationship(back_populates="identifiers")


# ---------------------------------------------------------------------------
# Phase 2: ingestion. Observations are bitemporal: see mia/bitemporal.py and docs/DATABASE.md.
# ---------------------------------------------------------------------------

SERIES_FREQUENCIES = ("D", "W", "M", "Q", "A", "I")
AVAILABILITY_RULE_NAMES = ("vintage", "next_day", "assumed_lag", "first_seen")
RUN_MODES = ("live", "replay")
RUN_STATUSES = ("running", "succeeded", "failed", "skipped")
CHECK_STATUSES = ("pass", "warn", "fail")


class EconomicSeries(Base, TimestampMixin):
    __tablename__ = "economic_series"
    __table_args__ = (
        CheckConstraint(_in_list("frequency", SERIES_FREQUENCIES), name="frequency"),
        CheckConstraint(_in_list("availability_rule", AVAILABILITY_RULE_NAMES), name="rule"),
        CheckConstraint("lag_days >= 0", name="lag_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(160), unique=True)
    source_code: Mapped[str] = mapped_column(String(64), index=True)
    source_series_id: Mapped[str] = mapped_column(String(160))
    name: Mapped[str] = mapped_column(String(255))
    unit: Mapped[str] = mapped_column(String(64))
    frequency: Mapped[str] = mapped_column(String(1))
    availability_rule: Mapped[str] = mapped_column(String(16))
    lag_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    description: Mapped[str | None] = mapped_column(Text)


class IngestionRun(Base, TimestampMixin):
    __tablename__ = "ingestion_runs"
    __table_args__ = (
        CheckConstraint(_in_list("mode", RUN_MODES), name="mode"),
        CheckConstraint(_in_list("status", RUN_STATUSES), name="status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_code: Mapped[str] = mapped_column(String(64), index=True)
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replay_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="RESTRICT")
    )
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    payload_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    parsed_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    inserted_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    unchanged_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    revision_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    conflict_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    skipped: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    error_message: Mapped[str | None] = mapped_column(Text)


class RawPayload(Base, TimestampMixin):
    __tablename__ = "raw_payloads"
    __table_args__ = (UniqueConstraint("source_code", "sha256", name="uq_raw_payloads_content"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_code: Mapped[str] = mapped_column(String(64))
    sha256: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(Text, comment="Request URL with credentials redacted")
    content_type: Mapped[str] = mapped_column(String(128))
    byte_size: Mapped[int] = mapped_column(Integer)
    storage_path: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IngestionRunPayload(Base):
    """Ordered raw payloads used by a run, so the run can be replayed from disk."""

    __tablename__ = "ingestion_run_payloads"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("raw_payloads.id", ondelete="RESTRICT"), index=True
    )
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class EconomicObservation(Base):
    __tablename__ = "economic_observations"
    __table_args__ = (
        UniqueConstraint(
            "series_id", "obs_date", "first_available", name="uq_economic_observations_version"
        ),
        Index("ix_economic_observations_series_date", "series_id", "obs_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    series_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("economic_series.id", ondelete="RESTRICT")
    )
    obs_date: Mapped[date] = mapped_column(Date)
    value: Mapped[Decimal] = mapped_column(Numeric(28, 10))
    first_available: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    vintage: Mapped[date | None] = mapped_column(Date)
    revision_observed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="RESTRICT")
    )
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DataQualityCheck(Base):
    __tablename__ = "data_quality_checks"
    __table_args__ = (CheckConstraint(_in_list("status", CHECK_STATUSES), name="status"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), index=True
    )
    series_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("economic_series.id", ondelete="RESTRICT")
    )
    check_name: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(8))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ---------------------------------------------------------------------------
# Phase 3: market data. Prices are stored raw; adjusted series are derived from corporate actions
# at read time (mia/market/adjust.py), so a corrected action changes adjusted history without
# touching stored prices. Every row carries source, run and first_available for point-in-time use.
# ---------------------------------------------------------------------------

PRICE_ADJUSTMENTS = ("raw", "vendor_adjusted")
CORPORATE_ACTION_TYPES = ("split", "cash_dividend", "symbol_change", "delisting", "merger")
EVENT_TYPES = (
    "fed_press_release",
    "fomc_meeting",
    "earnings_expected",
    "earnings_release",
    "non_reliance_restatement",
    "auditor_change",
    "officer_director_change",
    "material_agreement",
    "agreement_termination",
    "bankruptcy",
    "acquisition_disposition",
    "listing_notice",
    "change_in_control",
    "shareholder_vote",
    "other_8k",
)
EVENT_STATUSES = ("confirmed", "estimated")
EVENT_TIME_PRECISIONS = ("instant", "day")


class MarketPrice(Base):
    __tablename__ = "market_prices"
    __table_args__ = (
        UniqueConstraint(
            "asset_id",
            "price_date",
            "adjustment",
            "source_code",
            "first_available",
            name="uq_market_prices_version",
        ),
        CheckConstraint(_in_list("adjustment", PRICE_ADJUSTMENTS), name="adjustment"),
        CheckConstraint("open > 0 AND high > 0 AND low > 0 AND close > 0", name="positive"),
        CheckConstraint("low <= high", name="range_order"),
        CheckConstraint(
            "open BETWEEN low AND high AND close BETWEEN low AND high", name="ohlc_bounds"
        ),
        CheckConstraint("volume IS NULL OR volume >= 0", name="volume_non_negative"),
        Index("ix_market_prices_asset_date", "asset_id", "price_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    price_date: Mapped[date] = mapped_column(Date)
    adjustment: Mapped[str] = mapped_column(String(16), default="raw", server_default="raw")
    open: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    high: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    low: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    close: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    volume: Mapped[Decimal | None] = mapped_column(Numeric(28, 4))
    vwap: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    trade_count: Mapped[int | None] = mapped_column(Integer)
    source_code: Mapped[str] = mapped_column(String(64))
    first_available: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="RESTRICT")
    )
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MinuteBar(Base):
    """One completed minute of a stock's trading (raw prices, IEX feed).

    Only finished minutes are stored and the first copy of a minute is kept, so a stored bar
    never changes. Rows older than the retention window are deleted by the minute ingestion.
    """

    __tablename__ = "minute_bars"
    __table_args__ = (
        CheckConstraint("open > 0 AND high > 0 AND low > 0 AND close > 0", name="positive"),
        CheckConstraint("low <= high", name="range_order"),
        CheckConstraint(
            "open BETWEEN low AND high AND close BETWEEN low AND high", name="ohlc_bounds"
        ),
        CheckConstraint("volume IS NULL OR volume >= 0", name="volume_non_negative"),
        Index("ix_minute_bars_bar_time", "bar_time"),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("assets.id", ondelete="RESTRICT"), primary_key=True
    )
    bar_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    source_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    open: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    high: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    low: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    close: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    volume: Mapped[Decimal | None] = mapped_column(Numeric(28, 4))
    vwap: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    trade_count: Mapped[int | None] = mapped_column(Integer)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CorporateAction(Base):
    """Split, cash dividend, or an identity event (symbol change, merger, delisting).

    ``ratio`` is new shares per old share for a split (4 for a 4-for-1 split, 0.1 for a 1-for-10
    reverse split). ``cash_amount`` is the gross dividend per share in ``currency``.
    ``first_available`` is when we learned of the action, so as-of adjustments are point-in-time.
    """

    __tablename__ = "corporate_actions"
    __table_args__ = (
        UniqueConstraint(
            "asset_id",
            "action_type",
            "ex_date",
            "source_code",
            "first_available",
            name="uq_corporate_actions_version",
        ),
        CheckConstraint(_in_list("action_type", CORPORATE_ACTION_TYPES), name="action_type"),
        CheckConstraint(
            "(action_type = 'split' AND ratio IS NOT NULL AND ratio > 0 AND cash_amount IS NULL)"
            " OR (action_type = 'cash_dividend' AND cash_amount IS NOT NULL AND cash_amount >= 0"
            " AND ratio IS NULL)"
            " OR action_type IN ('symbol_change', 'delisting', 'merger')",
            name="payload_matches_type",
        ),
        Index("ix_corporate_actions_asset_ex", "asset_id", "ex_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    action_type: Mapped[str] = mapped_column(String(24))
    ex_date: Mapped[date] = mapped_column(Date)
    record_date: Mapped[date | None] = mapped_column(Date)
    pay_date: Mapped[date | None] = mapped_column(Date)
    ratio: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    cash_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    currency: Mapped[str | None] = mapped_column(String(3))
    source_code: Mapped[str] = mapped_column(String(64))
    first_available: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="RESTRICT")
    )
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MarketEvent(Base):
    """A dated market event: a scheduled Fed meeting, a published release, an 8-K filing or an
    estimated report date. ``external_id`` identifies the event within its source, so a changed
    event is a new version of the same event (``first_available``); rows are never updated.
    ``time_precision`` ``day`` means ``occurred_at`` is only the day, stored at 00:00 UTC.
    ``status`` ``estimated`` means a rule derived the date, not the source. ``asset_id`` is set
    only when the CIK maps to exactly one known asset.
    """

    __tablename__ = "market_events"
    __table_args__ = (
        UniqueConstraint(
            "source_code",
            "external_id",
            "first_available",
            name="uq_market_events_version",
        ),
        CheckConstraint(_in_list("event_type", EVENT_TYPES), name="event_type"),
        CheckConstraint(_in_list("status", EVENT_STATUSES), name="status"),
        CheckConstraint(_in_list("time_precision", EVENT_TIME_PRECISIONS), name="time_precision"),
        Index("ix_market_events_occurred", "occurred_at"),
        Index("ix_market_events_asset_occurred", "asset_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_code: Mapped[str] = mapped_column(String(64))
    external_id: Mapped[str] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16))
    time_precision: Mapped[str] = mapped_column(String(8))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    title: Mapped[str] = mapped_column(String(512))
    url: Mapped[str | None] = mapped_column(String(512))
    category: Mapped[str | None] = mapped_column(String(255))
    cik: Mapped[str | None] = mapped_column(String(10))
    asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    first_available: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="RESTRICT")
    )
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IndexMembership(Base):
    """A member is in an index on every day from ``member_from`` to ``member_to`` inclusive.
    ``member_to`` is NULL while the membership is open. A changed ``member_to`` from the same
    source is a new version (``first_available``), never an update."""

    __tablename__ = "index_memberships"
    __table_args__ = (
        UniqueConstraint(
            "index_asset_id",
            "member_asset_id",
            "member_from",
            "source_code",
            "first_available",
            name="uq_index_memberships_version",
        ),
        CheckConstraint("member_to IS NULL OR member_to >= member_from", name="interval_order"),
        CheckConstraint("index_asset_id <> member_asset_id", name="not_self"),
        Index("ix_index_memberships_index", "index_asset_id", "member_from"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    index_asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    member_asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    member_from: Mapped[date] = mapped_column(Date)
    member_to: Mapped[date | None] = mapped_column(Date)
    source_code: Mapped[str] = mapped_column(String(64))
    first_available: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="RESTRICT")
    )
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FeatureDefinition(Base, TimestampMixin):
    """Registry of computed features. A feature's values are immutable per (code, version)."""

    __tablename__ = "feature_definitions"
    __table_args__ = (
        UniqueConstraint("code", "version", name="uq_feature_definitions_version"),
        CheckConstraint("version >= 1", name="version_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    family: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(Text)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class MarketRegime(Base, TimestampMixin):
    """One dated regime label from one model run. Rows of a run are immutable.

    ``probability`` is set only by probabilistic models. Full-sample smoothed labels are
    retrospective descriptions and must not be read as what was known on ``date``.
    """

    __tablename__ = "market_regimes"
    __table_args__ = (
        UniqueConstraint("run_id", "model_code", "obs_date", name="uq_market_regimes_run_date"),
        CheckConstraint(
            "probability IS NULL OR (probability >= 0 AND probability <= 1)",
            name="probability_range",
        ),
        Index("ix_market_regimes_model_date", "model_code", "obs_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    model_code: Mapped[str] = mapped_column(String(64))
    obs_date: Mapped[date] = mapped_column(Date)
    label: Mapped[str] = mapped_column(String(32))
    probability: Mapped[float | None] = mapped_column(Double, nullable=True)
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class AssetRelationship(Base, TimestampMixin):
    """One tested relationship (pair summary or discovery candidate) from one research run.

    Statistics are associations in a historical sample. ``verdict`` and ``status`` come from the
    multiple-testing rules in ``mia.research``; the full record is kept in ``payload``.
    """

    __tablename__ = "asset_relationships"
    __table_args__ = (
        UniqueConstraint("run_id", "relation_key", name="uq_asset_relationships_run_key"),
        CheckConstraint("relation_kind IN ('pair', 'discovery')", name="relation_kind"),
        CheckConstraint("lag_days IS NULL OR lag_days >= 0", name="lag_non_negative"),
        CheckConstraint(
            "correlation IS NULL OR (correlation >= -1 AND correlation <= 1)",
            name="correlation_range",
        ),
        Index("ix_asset_relationships_codes", "left_code", "right_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    relation_kind: Mapped[str] = mapped_column(String(16))
    relation_key: Mapped[str] = mapped_column(String(160))
    left_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    right_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lag_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(48))
    verdict: Mapped[str | None] = mapped_column(String(64), nullable=True)
    obs_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    window_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    window_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    correlation: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)
    p_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    q_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


FORECAST_STATUSES = ("benchmark", "passed", "failed", "not_evaluated")
FORECAST_SPLITS = ("development", "holdout", "full")


class ForecastModel(Base, TimestampMixin):
    """One candidate model for one forecasting target in one run. ``status`` is set by the
    promotion gates in ``mia.forecasting``; a failed candidate stays in the table with its
    reasons."""

    __tablename__ = "forecast_models"
    __table_args__ = (
        UniqueConstraint("run_id", "target_code", "model_code", name="uq_forecast_models_run"),
        CheckConstraint(_in_list("status", FORECAST_STATUSES), name="status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    target_code: Mapped[str] = mapped_column(String(64))
    model_code: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    is_benchmark: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(16))
    description: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class ForecastEvaluation(Base, TimestampMixin):
    """Out-of-sample scores of one model on one split of one target. Rows of a run are immutable."""

    __tablename__ = "forecast_evaluations"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "target_code", "model_code", "split", name="uq_forecast_evaluations_run"
        ),
        CheckConstraint(_in_list("split", FORECAST_SPLITS), name="split"),
        CheckConstraint("n >= 0", name="n_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    target_code: Mapped[str] = mapped_column(String(64))
    model_code: Mapped[str] = mapped_column(String(32))
    split: Mapped[str] = mapped_column(String(12))
    n: Mapped[int] = mapped_column(Integer)
    mse: Mapped[float | None] = mapped_column(Double, nullable=True)
    mae: Mapped[float | None] = mapped_column(Double, nullable=True)
    benchmark_mse: Mapped[float | None] = mapped_column(Double, nullable=True)
    skill: Mapped[float | None] = mapped_column(Double, nullable=True)
    dm_stat: Mapped[float | None] = mapped_column(Double, nullable=True)
    dm_p: Mapped[float | None] = mapped_column(Double, nullable=True)
    q_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    hit_rate: Mapped[float | None] = mapped_column(Double, nullable=True)
    coverage: Mapped[float | None] = mapped_column(Double, nullable=True)
    interval_width: Mapped[float | None] = mapped_column(Double, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class Forecast(Base):
    """One out-of-sample prediction. ``origin_date`` is the availability date of the anchor
    observation; ``obs_date`` is the anchor's own date; ``realised`` is set once the target has
    been observed. Prediction rows of a run are immutable."""

    __tablename__ = "forecasts"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "target_code", "model_code", "obs_date", name="uq_forecasts_run_obs"
        ),
        CheckConstraint(_in_list("split", FORECAST_SPLITS), name="split"),
        Index("ix_forecasts_target_model", "target_code", "model_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    target_code: Mapped[str] = mapped_column(String(64))
    model_code: Mapped[str] = mapped_column(String(32))
    split: Mapped[str] = mapped_column(String(12))
    origin_date: Mapped[date] = mapped_column(Date)
    obs_date: Mapped[date] = mapped_column(Date)
    prediction: Mapped[float] = mapped_column(Double)
    lower: Mapped[float | None] = mapped_column(Double, nullable=True)
    upper: Mapped[float | None] = mapped_column(Double, nullable=True)
    realised: Mapped[float | None] = mapped_column(Double, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


AGENT_RUN_STATUSES = ("running", "completed", "partial", "failed")
AGENT_OUTPUT_STATUSES = ("completed", "blocked", "failed", "timed_out")
REPORT_KINDS = ("agent_answer", "autonomous_run")


class AgentRun(Base, TimestampMixin):
    """One question answered by the agent roster. ``known_at`` is the origin: only evidence first
    available at or before it is visible to any agent in the run."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(_in_list("status", AGENT_RUN_STATUSES), name="status"),
        Index("ix_agent_runs_started_at", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    question: Mapped[str] = mapped_column(Text)
    trigger: Mapped[str] = mapped_column(String(16), default="request", server_default="request")
    event_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    topics: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    selected_agents: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    status: Mapped[str] = mapped_column(String(16))
    known_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rounds: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    trace: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentOutput(Base, TimestampMixin):
    """What one agent produced in one round of a run. Claims cite evidence keys only."""

    __tablename__ = "agent_outputs"
    __table_args__ = (
        UniqueConstraint("run_id", "agent_code", "round", name="uq_agent_outputs_run"),
        CheckConstraint(_in_list("status", AGENT_OUTPUT_STATUSES), name="status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True
    )
    agent_code: Mapped[str] = mapped_column(String(48))
    round: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    claims: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    gaps: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    evidence_requests: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    evidence_used: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    log: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ResearchReport(Base, TimestampMixin):
    """A written report. ``agent_answer`` reports come from ``mia agents ask``; ``autonomous_run``
    reports come from the Phase 9 research loop. Reports are never edited after creation."""

    __tablename__ = "research_reports"
    __table_args__ = (
        CheckConstraint(_in_list("kind", REPORT_KINDS), name="kind"),
        Index("ix_research_reports_run_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(24))
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    title: Mapped[str] = mapped_column(String(512))
    answer: Mapped[str] = mapped_column(Text)
    body: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class ResearchMemory(Base, TimestampMixin):
    """Remembered past research. Recall is context only: a memory is never evidence for a new
    claim and always carries the report it came from."""

    __tablename__ = "research_memory"
    __table_args__ = (Index("ix_research_memory_topics", "topics", postgresql_using="gin"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_reports.id", ondelete="CASCADE"), unique=True
    )
    question: Mapped[str] = mapped_column(Text)
    topics: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    answer: Mapped[str] = mapped_column(Text)
    evidence_keys: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    known_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


AUTONOMOUS_RUN_STATUSES = ("running", "completed", "failed")
MONITOR_DECISIONS = ("holding", "degraded", "awaiting_data")


class AutonomousRun(Base, TimestampMixin):
    """One pass of the autonomous loop over the research panel. The archive JSON next to the
    database holds the full record; these columns keep the run queryable."""

    __tablename__ = "autonomous_runs"
    __table_args__ = (
        CheckConstraint(_in_list("status", AUTONOMOUS_RUN_STATUSES), name="status"),
        Index("ix_autonomous_runs_started_at", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    status: Mapped[str] = mapped_column(String(16))
    data_mode: Mapped[str] = mapped_column(String(16))
    panel_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    panel_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    split_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    holdout_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    tested_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    validated_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status_counts: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    panel: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    archive_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResearchHypothesis(Base, TimestampMixin):
    """A generated hypothesis. ``status`` is the current status; its history is in
    ``research_status_events``, which is append-only."""

    __tablename__ = "research_hypotheses"
    __table_args__ = (
        UniqueConstraint("run_id", "hypothesis_key", name="uq_research_hypotheses_run"),
        CheckConstraint(_in_list("status", HYPOTHESIS_STATUS_NAMES), name="status"),
        Index("ix_research_hypotheses_key", "hypothesis_key"),
        Index("ix_research_hypotheses_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("autonomous_runs.id", ondelete="CASCADE"), index=True
    )
    hypothesis_key: Mapped[str] = mapped_column(String(160))
    rank: Mapped[int] = mapped_column(Integer)
    left_code: Mapped[str] = mapped_column(String(64))
    right_code: Mapped[str] = mapped_column(String(64))
    lag_days: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    status_reason: Mapped[str] = mapped_column(Text)
    rank_score: Mapped[float] = mapped_column(Double)
    novelty: Mapped[float] = mapped_column(Double)
    importance: Mapped[float] = mapped_column(Double)
    testability: Mapped[float] = mapped_column(Double)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class ResearchExperiment(Base, TimestampMixin):
    """The design of the test run for one hypothesis: estimator, split, thresholds and the hash
    of the exact joined sample."""

    __tablename__ = "research_experiments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    hypothesis_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_hypotheses.id", ondelete="CASCADE"), unique=True
    )
    design: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    data_hash: Mapped[str] = mapped_column(String(64))


class ResearchResult(Base, TimestampMixin):
    """One statistical stage of an experiment: in-sample, halves, holdout or controlled."""

    __tablename__ = "research_results"
    __table_args__ = (UniqueConstraint("experiment_id", "stage", name="uq_research_results_stage"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    experiment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_experiments.id", ondelete="CASCADE"), index=True
    )
    stage: Mapped[str] = mapped_column(String(48))
    n: Mapped[int] = mapped_column(Integer)
    r: Mapped[float | None] = mapped_column(Double, nullable=True)
    p_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    q_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    ci_low: Mapped[float | None] = mapped_column(Double, nullable=True)
    ci_high: Mapped[float | None] = mapped_column(Double, nullable=True)
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class ResearchStatusEvent(Base):
    """Append-only status history. A database trigger rejects updates and deletes."""

    __tablename__ = "research_status_events"
    __table_args__ = (
        UniqueConstraint("hypothesis_id", "seq", name="uq_research_status_events_seq"),
        CheckConstraint(_in_list("status", HYPOTHESIS_STATUS_NAMES), name="status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    hypothesis_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_hypotheses.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ResearchMonitorCheck(Base):
    """One re-test of a Validated hypothesis on observations after its holdout end."""

    __tablename__ = "research_monitor_checks"
    __table_args__ = (CheckConstraint(_in_list("decision", MONITOR_DECISIONS), name="decision"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    hypothesis_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_hypotheses.id", ondelete="CASCADE"), index=True
    )
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    after_date: Mapped[date] = mapped_column(Date)
    through_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    decision: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    n: Mapped[int] = mapped_column(Integer)
    r: Mapped[float | None] = mapped_column(Double, nullable=True)
    p_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    q_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    data_hash: Mapped[str] = mapped_column(String(64))


PAPER_SIDES = ("buy", "sell")
PAPER_ORDER_STATUSES = ("filled", "rejected")
PAPER_EVENT_KINDS = ("account_created", "kill_switch_on", "kill_switch_off")


class PaperAccount(Base, TimestampMixin):
    """Simulated account. Cash never goes negative; the kill switch blocks every order."""

    __tablename__ = "paper_accounts"
    __table_args__ = (
        CheckConstraint("starting_cash > 0", name="starting_cash_positive"),
        CheckConstraint("cash >= 0", name="cash_non_negative"),
        CheckConstraint("fee_bps >= 0 AND fee_bps <= 100", name="fee_bps_range"),
        CheckConstraint(
            "max_position_fraction > 0 AND max_position_fraction <= 1", name="position_fraction"
        ),
        CheckConstraint(
            "max_drawdown_fraction > 0 AND max_drawdown_fraction < 1", name="drawdown_fraction"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    starting_cash: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    cash: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    fee_bps: Mapped[Decimal] = mapped_column(Numeric(8, 3))
    max_position_fraction: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    max_drawdown_fraction: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    peak_equity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    kill_switch: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class PaperPosition(Base, TimestampMixin):
    __tablename__ = "paper_positions"
    __table_args__ = (
        UniqueConstraint("account_id", "asset_id", name="uq_paper_positions_account_asset"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("avg_cost > 0", name="avg_cost_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    avg_cost: Mapped[Decimal] = mapped_column(Numeric(18, 6))


class PaperOrder(Base):
    """Append-only order log: filled and rejected orders both kept, with the reason."""

    __tablename__ = "paper_orders"
    __table_args__ = (
        CheckConstraint(_in_list("side", PAPER_SIDES), name="side"),
        CheckConstraint(_in_list("status", PAPER_ORDER_STATUSES), name="status"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("status = 'rejected' OR price IS NOT NULL", name="filled_has_price"),
        Index("ix_paper_orders_account_created", "account_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paper_accounts.id", ondelete="RESTRICT")
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    side: Mapped[str] = mapped_column(String(8))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    status: Mapped[str] = mapped_column(String(12))
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    price_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    price_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notional: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=0, server_default="0")
    fee: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=0, server_default="0")
    realized_pnl: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    cash_after: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PaperEvent(Base):
    """Audit trail for account-level changes such as the kill switch."""

    __tablename__ = "paper_events"
    __table_args__ = (CheckConstraint(_in_list("kind", PAPER_EVENT_KINDS), name="kind"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paper_accounts.id", ondelete="RESTRICT"), index=True
    )
    kind: Mapped[str] = mapped_column(String(32))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
