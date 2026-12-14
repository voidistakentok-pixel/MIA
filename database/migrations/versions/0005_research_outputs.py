"""Persist research outputs: market regimes and asset relationships (Phase 4)

Revision ID: 0005_research_outputs
Revises: 0004_versioned_actions
Create Date: 2026-12-13 21:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_research_outputs"
down_revision: str | None = "0004_versioned_actions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "market_regimes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("model_code", sa.String(length=64), nullable=False),
        sa.Column("obs_date", sa.Date(), nullable=False),
        sa.Column("label", sa.String(length=32), nullable=False),
        sa.Column("probability", sa.Double(), nullable=True),
        sa.Column(
            "features",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "probability IS NULL OR (probability >= 0 AND probability <= 1)",
            name=op.f("ck_market_regimes_probability_range"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_market_regimes")),
        sa.UniqueConstraint("run_id", "model_code", "obs_date", name="uq_market_regimes_run_date"),
    )
    op.create_index(op.f("ix_market_regimes_run_id"), "market_regimes", ["run_id"], unique=False)
    op.create_index(
        "ix_market_regimes_model_date", "market_regimes", ["model_code", "obs_date"], unique=False
    )

    op.create_table(
        "asset_relationships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("relation_kind", sa.String(length=16), nullable=False),
        sa.Column("relation_key", sa.String(length=160), nullable=False),
        sa.Column("left_code", sa.String(length=64), nullable=True),
        sa.Column("right_code", sa.String(length=64), nullable=True),
        sa.Column("lag_days", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=48), nullable=False),
        sa.Column("verdict", sa.String(length=64), nullable=True),
        sa.Column("obs_count", sa.Integer(), nullable=True),
        sa.Column("window_start", sa.Date(), nullable=True),
        sa.Column("window_end", sa.Date(), nullable=True),
        sa.Column("correlation", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column("p_value", sa.Double(), nullable=True),
        sa.Column("q_value", sa.Double(), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "relation_kind IN ('pair', 'discovery')",
            name=op.f("ck_asset_relationships_relation_kind"),
        ),
        sa.CheckConstraint(
            "lag_days IS NULL OR lag_days >= 0",
            name=op.f("ck_asset_relationships_lag_non_negative"),
        ),
        sa.CheckConstraint(
            "correlation IS NULL OR (correlation >= -1 AND correlation <= 1)",
            name=op.f("ck_asset_relationships_correlation_range"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asset_relationships")),
        sa.UniqueConstraint("run_id", "relation_key", name="uq_asset_relationships_run_key"),
    )
    op.create_index(
        op.f("ix_asset_relationships_run_id"), "asset_relationships", ["run_id"], unique=False
    )
    op.create_index(
        "ix_asset_relationships_codes",
        "asset_relationships",
        ["left_code", "right_code"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_asset_relationships_codes", table_name="asset_relationships")
    op.drop_index(op.f("ix_asset_relationships_run_id"), table_name="asset_relationships")
    op.drop_table("asset_relationships")
    op.drop_index("ix_market_regimes_model_date", table_name="market_regimes")
    op.drop_index(op.f("ix_market_regimes_run_id"), table_name="market_regimes")
    op.drop_table("market_regimes")
