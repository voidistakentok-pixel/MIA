"""One-minute stock bars for the minute chart and the minute forecast

Revision ID: 0011_minute_bars
Revises: 0010_paper
Create Date: 2026-12-19 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_minute_bars"
down_revision: str | None = "0010_paper"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "minute_bars",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("bar_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_code", sa.String(length=64), nullable=False),
        sa.Column("open", sa.Numeric(18, 6), nullable=False),
        sa.Column("high", sa.Numeric(18, 6), nullable=False),
        sa.Column("low", sa.Numeric(18, 6), nullable=False),
        sa.Column("close", sa.Numeric(18, 6), nullable=False),
        sa.Column("volume", sa.Numeric(28, 4), nullable=True),
        sa.Column("vwap", sa.Numeric(18, 6), nullable=True),
        sa.Column("trade_count", sa.Integer(), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "open > 0 AND high > 0 AND low > 0 AND close > 0",
            name=op.f("ck_minute_bars_positive"),
        ),
        sa.CheckConstraint("low <= high", name=op.f("ck_minute_bars_range_order")),
        sa.CheckConstraint(
            "open BETWEEN low AND high AND close BETWEEN low AND high",
            name=op.f("ck_minute_bars_ohlc_bounds"),
        ),
        sa.CheckConstraint(
            "volume IS NULL OR volume >= 0",
            name=op.f("ck_minute_bars_volume_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_minute_bars_asset_id_assets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("asset_id", "bar_time", "source_code", name=op.f("pk_minute_bars")),
    )
    op.create_index(op.f("ix_minute_bars_bar_time"), "minute_bars", ["bar_time"])


def downgrade() -> None:
    op.drop_index(op.f("ix_minute_bars_bar_time"), table_name="minute_bars")
    op.drop_table("minute_bars")
