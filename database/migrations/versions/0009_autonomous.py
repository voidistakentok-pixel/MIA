"""Autonomous research loop: runs, hypotheses, experiments, results, status history (Phase 9)

Revision ID: 0009_autonomous
Revises: 0008_agents
Create Date: 2026-12-17 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_autonomous"
down_revision: str | None = "0008_agents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AUTONOMOUS_RUN_STATUSES = ("running", "completed", "failed")
HYPOTHESIS_STATUSES = (
    "Proposed",
    "Awaiting data",
    "Testing",
    "Failed",
    "Inconclusive",
    "Validated",
    "Degraded",
)
MONITOR_DECISIONS = ("holding", "degraded", "awaiting_data")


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


def _jsonb(name: str, default: str) -> sa.Column:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        server_default=default,
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "autonomous_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("data_mode", sa.String(length=16), nullable=False),
        sa.Column("panel_start", sa.Date(), nullable=True),
        sa.Column("panel_end", sa.Date(), nullable=True),
        sa.Column("split_date", sa.Date(), nullable=True),
        sa.Column("holdout_end", sa.Date(), nullable=True),
        sa.Column("candidate_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tested_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("validated_count", sa.Integer(), server_default="0", nullable=False),
        _jsonb("status_counts", "{}"),
        _jsonb("panel", "{}"),
        sa.Column("archive_path", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            _in_list("status", AUTONOMOUS_RUN_STATUSES),
            name=op.f("ck_autonomous_runs_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_autonomous_runs")),
    )
    op.create_index(
        "ix_autonomous_runs_started_at", "autonomous_runs", ["started_at"], unique=False
    )

    op.create_table(
        "research_hypotheses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("hypothesis_key", sa.String(length=160), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("left_code", sa.String(length=64), nullable=False),
        sa.Column("right_code", sa.String(length=64), nullable=False),
        sa.Column("lag_days", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=False),
        sa.Column("rank_score", sa.Double(), nullable=False),
        sa.Column("novelty", sa.Double(), nullable=False),
        sa.Column("importance", sa.Double(), nullable=False),
        sa.Column("testability", sa.Double(), nullable=False),
        _jsonb("payload", "{}"),
        *_timestamps(),
        sa.CheckConstraint(
            _in_list("status", HYPOTHESIS_STATUSES), name=op.f("ck_research_hypotheses_status")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["autonomous_runs.id"],
            name=op.f("fk_research_hypotheses_run_id_autonomous_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_hypotheses")),
        sa.UniqueConstraint("run_id", "hypothesis_key", name="uq_research_hypotheses_run"),
    )
    op.create_index(
        op.f("ix_research_hypotheses_run_id"), "research_hypotheses", ["run_id"], unique=False
    )
    op.create_index(
        "ix_research_hypotheses_key", "research_hypotheses", ["hypothesis_key"], unique=False
    )
    op.create_index(
        "ix_research_hypotheses_status", "research_hypotheses", ["status"], unique=False
    )

    op.create_table(
        "research_experiments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hypothesis_id", sa.Uuid(), nullable=False),
        _jsonb("design", "{}"),
        sa.Column("data_hash", sa.String(length=64), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["hypothesis_id"],
            ["research_hypotheses.id"],
            name=op.f("fk_research_experiments_hypothesis_id_research_hypotheses"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_experiments")),
        sa.UniqueConstraint("hypothesis_id", name=op.f("uq_research_experiments_hypothesis_id")),
    )

    op.create_table(
        "research_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("stage", sa.String(length=48), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("r", sa.Double(), nullable=True),
        sa.Column("p_value", sa.Double(), nullable=True),
        sa.Column("q_value", sa.Double(), nullable=True),
        sa.Column("ci_low", sa.Double(), nullable=True),
        sa.Column("ci_high", sa.Double(), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["experiment_id"],
            ["research_experiments.id"],
            name=op.f("fk_research_results_experiment_id_research_experiments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_results")),
        sa.UniqueConstraint("experiment_id", "stage", name="uq_research_results_stage"),
    )
    op.create_index(
        op.f("ix_research_results_experiment_id"),
        "research_results",
        ["experiment_id"],
        unique=False,
    )

    op.create_table(
        "research_status_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hypothesis_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            _in_list("status", HYPOTHESIS_STATUSES),
            name=op.f("ck_research_status_events_status"),
        ),
        sa.ForeignKeyConstraint(
            ["hypothesis_id"],
            ["research_hypotheses.id"],
            name=op.f("fk_research_status_events_hypothesis_id_research_hypotheses"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_status_events")),
        sa.UniqueConstraint("hypothesis_id", "seq", name="uq_research_status_events_seq"),
    )
    op.create_index(
        op.f("ix_research_status_events_hypothesis_id"),
        "research_status_events",
        ["hypothesis_id"],
        unique=False,
    )
    op.execute(
        """
        CREATE FUNCTION research_status_events_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'research_status_events is append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER research_status_events_no_change
        BEFORE UPDATE OR DELETE ON research_status_events
        FOR EACH ROW EXECUTE FUNCTION research_status_events_append_only()
        """
    )

    op.create_table(
        "research_monitor_checks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("hypothesis_id", sa.Uuid(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("after_date", sa.Date(), nullable=False),
        sa.Column("through_date", sa.Date(), nullable=True),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("r", sa.Double(), nullable=True),
        sa.Column("p_value", sa.Double(), nullable=True),
        sa.Column("q_value", sa.Double(), nullable=True),
        sa.Column("data_hash", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            _in_list("decision", MONITOR_DECISIONS),
            name=op.f("ck_research_monitor_checks_decision"),
        ),
        sa.ForeignKeyConstraint(
            ["hypothesis_id"],
            ["research_hypotheses.id"],
            name=op.f("fk_research_monitor_checks_hypothesis_id_research_hypotheses"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_monitor_checks")),
    )
    op.create_index(
        op.f("ix_research_monitor_checks_hypothesis_id"),
        "research_monitor_checks",
        ["hypothesis_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_research_monitor_checks_hypothesis_id"), table_name="research_monitor_checks"
    )
    op.drop_table("research_monitor_checks")
    op.execute("DROP TRIGGER IF EXISTS research_status_events_no_change ON research_status_events")
    op.execute("DROP FUNCTION IF EXISTS research_status_events_append_only()")
    op.drop_index(
        op.f("ix_research_status_events_hypothesis_id"), table_name="research_status_events"
    )
    op.drop_table("research_status_events")
    op.drop_index(op.f("ix_research_results_experiment_id"), table_name="research_results")
    op.drop_table("research_results")
    op.drop_table("research_experiments")
    op.drop_index("ix_research_hypotheses_status", table_name="research_hypotheses")
    op.drop_index("ix_research_hypotheses_key", table_name="research_hypotheses")
    op.drop_index(op.f("ix_research_hypotheses_run_id"), table_name="research_hypotheses")
    op.drop_table("research_hypotheses")
    op.drop_index("ix_autonomous_runs_started_at", table_name="autonomous_runs")
    op.drop_table("autonomous_runs")
