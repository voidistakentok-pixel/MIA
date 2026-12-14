"""Agent roster: runs, per-agent outputs, research reports and memory (Phase 8)

Revision ID: 0008_agents
Revises: 0007_forecasting
Create Date: 2026-12-16 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_agents"
down_revision: str | None = "0007_forecasting"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AGENT_RUN_STATUSES = ("running", "completed", "partial", "failed")
AGENT_OUTPUT_STATUSES = ("completed", "blocked", "failed", "timed_out")
REPORT_KINDS = ("agent_answer", "autonomous_run")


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
        "agent_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("trigger", sa.String(length=16), server_default="request", nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        _jsonb("topics", "[]"),
        _jsonb("selected_agents", "[]"),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("known_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rounds", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        _jsonb("trace", "{}"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            _in_list("status", AGENT_RUN_STATUSES), name=op.f("ck_agent_runs_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_runs")),
    )
    op.create_index("ix_agent_runs_started_at", "agent_runs", ["started_at"], unique=False)

    op.create_table(
        "agent_outputs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("agent_code", sa.String(length=48), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        _jsonb("claims", "[]"),
        _jsonb("gaps", "[]"),
        _jsonb("evidence_requests", "[]"),
        _jsonb("evidence_used", "[]"),
        _jsonb("payload", "{}"),
        _jsonb("log", "[]"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), server_default="0", nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            _in_list("status", AGENT_OUTPUT_STATUSES), name=op.f("ck_agent_outputs_status")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["agent_runs.id"],
            name=op.f("fk_agent_outputs_run_id_agent_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_outputs")),
        sa.UniqueConstraint("run_id", "agent_code", "round", name="uq_agent_outputs_run"),
    )
    op.create_index(op.f("ix_agent_outputs_run_id"), "agent_outputs", ["run_id"], unique=False)

    op.create_table(
        "research_reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        _jsonb("body", "{}"),
        *_timestamps(),
        sa.CheckConstraint(_in_list("kind", REPORT_KINDS), name=op.f("ck_research_reports_kind")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_reports")),
    )
    op.create_index("ix_research_reports_run_id", "research_reports", ["run_id"], unique=False)

    op.create_table(
        "research_memory",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("report_id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        _jsonb("topics", "[]"),
        sa.Column("answer", sa.Text(), nullable=False),
        _jsonb("evidence_keys", "[]"),
        sa.Column("known_at", sa.DateTime(timezone=True), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["research_reports.id"],
            name=op.f("fk_research_memory_report_id_research_reports"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_memory")),
        sa.UniqueConstraint("report_id", name=op.f("uq_research_memory_report_id")),
    )
    op.create_index(
        "ix_research_memory_topics",
        "research_memory",
        ["topics"],
        unique=False,
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_research_memory_topics", table_name="research_memory")
    op.drop_table("research_memory")
    op.drop_index("ix_research_reports_run_id", table_name="research_reports")
    op.drop_table("research_reports")
    op.drop_index(op.f("ix_agent_outputs_run_id"), table_name="agent_outputs")
    op.drop_table("agent_outputs")
    op.drop_index("ix_agent_runs_started_at", table_name="agent_runs")
    op.drop_table("agent_runs")
