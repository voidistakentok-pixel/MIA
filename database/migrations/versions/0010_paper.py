"""Paper trading: simulated accounts, positions, order log and audit events (Phase H)

Revision ID: 0010_paper
Revises: 0009_autonomous
Create Date: 2026-12-18 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_paper"
down_revision: str | None = "0009_autonomous"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PAPER_SIDES = ("buy", "sell")
PAPER_ORDER_STATUSES = ("filled", "rejected")
PAPER_EVENT_KINDS = ("account_created", "kill_switch_on", "kill_switch_off")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "paper_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("starting_cash", sa.Numeric(18, 4), nullable=False),
        sa.Column("cash", sa.Numeric(18, 4), nullable=False),
        sa.Column("fee_bps", sa.Numeric(8, 3), nullable=False),
        sa.Column("max_position_fraction", sa.Numeric(6, 4), nullable=False),
        sa.Column("max_drawdown_fraction", sa.Numeric(6, 4), nullable=False),
        sa.Column("peak_equity", sa.Numeric(18, 4), nullable=False),
        sa.Column("kill_switch", sa.Boolean(), server_default="false", nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "starting_cash > 0", name=op.f("ck_paper_accounts_starting_cash_positive")
        ),
        sa.CheckConstraint("cash >= 0", name=op.f("ck_paper_accounts_cash_non_negative")),
        sa.CheckConstraint(
            "fee_bps >= 0 AND fee_bps <= 100", name=op.f("ck_paper_accounts_fee_bps_range")
        ),
        sa.CheckConstraint(
            "max_position_fraction > 0 AND max_position_fraction <= 1",
            name=op.f("ck_paper_accounts_position_fraction"),
        ),
        sa.CheckConstraint(
            "max_drawdown_fraction > 0 AND max_drawdown_fraction < 1",
            name=op.f("ck_paper_accounts_drawdown_fraction"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_paper_accounts")),
        sa.UniqueConstraint("name", name=op.f("uq_paper_accounts_name")),
    )

    op.create_table(
        "paper_positions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        sa.Column("avg_cost", sa.Numeric(18, 6), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_paper_positions_quantity_positive")),
        sa.CheckConstraint("avg_cost > 0", name=op.f("ck_paper_positions_avg_cost_positive")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["paper_accounts.id"],
            name=op.f("fk_paper_positions_account_id_paper_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_paper_positions_asset_id_assets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_paper_positions")),
        sa.UniqueConstraint("account_id", "asset_id", name="uq_paper_positions_account_asset"),
    )
    op.create_index(
        op.f("ix_paper_positions_account_id"), "paper_positions", ["account_id"], unique=False
    )

    op.create_table(
        "paper_orders",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("price", sa.Numeric(18, 6), nullable=True),
        sa.Column("price_date", sa.Date(), nullable=True),
        sa.Column("price_source", sa.String(length=64), nullable=True),
        sa.Column("notional", sa.Numeric(18, 4), server_default="0", nullable=False),
        sa.Column("fee", sa.Numeric(18, 4), server_default="0", nullable=False),
        sa.Column("realized_pnl", sa.Numeric(18, 4), nullable=True),
        sa.Column("cash_after", sa.Numeric(18, 4), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(_in_list("side", PAPER_SIDES), name=op.f("ck_paper_orders_side")),
        sa.CheckConstraint(
            _in_list("status", PAPER_ORDER_STATUSES), name=op.f("ck_paper_orders_status")
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_paper_orders_quantity_positive")),
        sa.CheckConstraint(
            "status = 'rejected' OR price IS NOT NULL",
            name=op.f("ck_paper_orders_filled_has_price"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["paper_accounts.id"],
            name=op.f("fk_paper_orders_account_id_paper_accounts"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_paper_orders_asset_id_assets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_paper_orders")),
    )
    op.create_index(
        "ix_paper_orders_account_created",
        "paper_orders",
        ["account_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "paper_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(_in_list("kind", PAPER_EVENT_KINDS), name=op.f("ck_paper_events_kind")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["paper_accounts.id"],
            name=op.f("fk_paper_events_account_id_paper_accounts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_paper_events")),
    )
    op.create_index(
        op.f("ix_paper_events_account_id"), "paper_events", ["account_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_paper_events_account_id"), table_name="paper_events")
    op.drop_table("paper_events")
    op.drop_index("ix_paper_orders_account_created", table_name="paper_orders")
    op.drop_table("paper_orders")
    op.drop_index(op.f("ix_paper_positions_account_id"), table_name="paper_positions")
    op.drop_table("paper_positions")
    op.drop_table("paper_accounts")
