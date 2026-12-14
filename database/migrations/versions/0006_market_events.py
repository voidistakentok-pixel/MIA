"""Store dated market events from Fed, FOMC and SEC 8-K sources (Phase 6)

Revision ID: 0006_market_events
Revises: 0005_research_outputs
Create Date: 2026-12-14 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_market_events"
down_revision: str | None = "0005_research_outputs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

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


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "market_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_code", sa.String(length=64), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("time_precision", sa.String(length=8), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("url", sa.String(length=512), nullable=True),
        sa.Column("category", sa.String(length=255), nullable=True),
        sa.Column("cik", sa.String(length=10), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column(
            "attributes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("first_available", sa.DateTime(timezone=True), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            _in_list("event_type", EVENT_TYPES), name=op.f("ck_market_events_event_type")
        ),
        sa.CheckConstraint(
            _in_list("status", ("confirmed", "estimated")), name=op.f("ck_market_events_status")
        ),
        sa.CheckConstraint(
            _in_list("time_precision", ("instant", "day")),
            name=op.f("ck_market_events_time_precision"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_market_events_asset_id_assets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["ingestion_runs.id"],
            name=op.f("fk_market_events_run_id_ingestion_runs"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_market_events")),
        sa.UniqueConstraint(
            "source_code",
            "external_id",
            "first_available",
            name="uq_market_events_version",
        ),
    )
    op.create_index("ix_market_events_occurred", "market_events", ["occurred_at"], unique=False)
    op.create_index(
        "ix_market_events_asset_occurred",
        "market_events",
        ["asset_id", "occurred_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_market_events_asset_occurred", table_name="market_events")
    op.drop_index("ix_market_events_occurred", table_name="market_events")
    op.drop_table("market_events")
