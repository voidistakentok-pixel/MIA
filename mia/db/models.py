"""Phase 1 relational schema: reference data only.

Market prices, fundamentals, news, and bitemporal observation tables are added in later phases
(see docs/DATABASE.md). Every table here has a UUID primary key and created/updated timestamps.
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
            "id_type", "id_value", "asset_id", "valid_from", name="uq_asset_identifiers_identifier"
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
