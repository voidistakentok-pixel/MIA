"""Forecasting laboratory: candidate models, out-of-sample evaluations and predictions (Phase 7)

Revision ID: 0007_forecasting
Revises: 0006_market_events
Create Date: 2026-12-15 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_forecasting"
down_revision: str | None = "0006_market_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FORECAST_STATUSES = ("benchmark", "passed", "failed", "not_evaluated")
FORECAST_SPLITS = ("development", "holdout", "full")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "forecast_models",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("target_code", sa.String(length=64), nullable=False),
        sa.Column("model_code", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("is_benchmark", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "payload",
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
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            _in_list("status", FORECAST_STATUSES), name=op.f("ck_forecast_models_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forecast_models")),
        sa.UniqueConstraint("run_id", "target_code", "model_code", name="uq_forecast_models_run"),
    )
    op.create_index(op.f("ix_forecast_models_run_id"), "forecast_models", ["run_id"], unique=False)

    op.create_table(
        "forecast_evaluations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("target_code", sa.String(length=64), nullable=False),
        sa.Column("model_code", sa.String(length=32), nullable=False),
        sa.Column("split", sa.String(length=12), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("mse", sa.Double(), nullable=True),
        sa.Column("mae", sa.Double(), nullable=True),
        sa.Column("benchmark_mse", sa.Double(), nullable=True),
        sa.Column("skill", sa.Double(), nullable=True),
        sa.Column("dm_stat", sa.Double(), nullable=True),
        sa.Column("dm_p", sa.Double(), nullable=True),
        sa.Column("q_value", sa.Double(), nullable=True),
        sa.Column("hit_rate", sa.Double(), nullable=True),
        sa.Column("coverage", sa.Double(), nullable=True),
        sa.Column("interval_width", sa.Double(), nullable=True),
        sa.Column(
            "payload",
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
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            _in_list("split", FORECAST_SPLITS),
            name=op.f("ck_forecast_evaluations_split"),
        ),
        sa.CheckConstraint("n >= 0", name=op.f("ck_forecast_evaluations_n_non_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forecast_evaluations")),
        sa.UniqueConstraint(
            "run_id",
            "target_code",
            "model_code",
            "split",
            name="uq_forecast_evaluations_run",
        ),
    )
    op.create_index(
        op.f("ix_forecast_evaluations_run_id"),
        "forecast_evaluations",
        ["run_id"],
        unique=False,
    )

    op.create_table(
        "forecasts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("target_code", sa.String(length=64), nullable=False),
        sa.Column("model_code", sa.String(length=32), nullable=False),
        sa.Column("split", sa.String(length=12), nullable=False),
        sa.Column("origin_date", sa.Date(), nullable=False),
        sa.Column("obs_date", sa.Date(), nullable=False),
        sa.Column("prediction", sa.Double(), nullable=False),
        sa.Column("lower", sa.Double(), nullable=True),
        sa.Column("upper", sa.Double(), nullable=True),
        sa.Column("realised", sa.Double(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(_in_list("split", FORECAST_SPLITS), name=op.f("ck_forecasts_split")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forecasts")),
        sa.UniqueConstraint(
            "run_id", "target_code", "model_code", "obs_date", name="uq_forecasts_run_obs"
        ),
    )
    op.create_index(op.f("ix_forecasts_run_id"), "forecasts", ["run_id"], unique=False)
    op.create_index(
        "ix_forecasts_target_model", "forecasts", ["target_code", "model_code"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_forecasts_target_model", table_name="forecasts")
    op.drop_index(op.f("ix_forecasts_run_id"), table_name="forecasts")
    op.drop_table("forecasts")
    op.drop_index(op.f("ix_forecast_evaluations_run_id"), table_name="forecast_evaluations")
    op.drop_table("forecast_evaluations")
    op.drop_index(op.f("ix_forecast_models_run_id"), table_name="forecast_models")
    op.drop_table("forecast_models")
