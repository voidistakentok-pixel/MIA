"""Version corporate actions and index memberships by first_available (Phase 3)

Revision ID: 0004_versioned_actions
Revises: 0003_market_engine
Create Date: 2026-12-13 20:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_versioned_actions"
down_revision: str | None = "0003_market_engine"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A correction from the same source is a new version, not a conflict. Widening the unique key
    # to include first_available keeps every version and every earlier answer reproducible.
    op.drop_constraint("uq_corporate_actions_event", "corporate_actions", type_="unique")
    op.create_unique_constraint(
        "uq_corporate_actions_version",
        "corporate_actions",
        ["asset_id", "action_type", "ex_date", "source_code", "first_available"],
    )
    op.drop_constraint("uq_index_memberships_interval", "index_memberships", type_="unique")
    op.create_unique_constraint(
        "uq_index_memberships_version",
        "index_memberships",
        ["index_asset_id", "member_asset_id", "member_from", "source_code", "first_available"],
    )


def downgrade() -> None:
    # The narrower keys cannot hold superseded versions. Keep only the latest version of each
    # business key and discard the rest. Those rows are not lost for good: they are rebuilt by
    # replaying the raw payloads stored for their ingestion runs.
    op.execute(
        sa.text(
            "DELETE FROM index_memberships a USING index_memberships b "
            "WHERE a.index_asset_id = b.index_asset_id AND a.member_asset_id = b.member_asset_id "
            "AND a.member_from = b.member_from AND a.source_code = b.source_code "
            "AND a.first_available < b.first_available"
        )
    )
    op.execute(
        sa.text(
            "DELETE FROM corporate_actions a USING corporate_actions b "
            "WHERE a.asset_id = b.asset_id AND a.action_type = b.action_type "
            "AND a.ex_date = b.ex_date AND a.source_code = b.source_code "
            "AND a.first_available < b.first_available"
        )
    )
    op.drop_constraint("uq_index_memberships_version", "index_memberships", type_="unique")
    op.create_unique_constraint(
        "uq_index_memberships_interval",
        "index_memberships",
        ["index_asset_id", "member_asset_id", "member_from", "source_code"],
    )
    op.drop_constraint("uq_corporate_actions_version", "corporate_actions", type_="unique")
    op.create_unique_constraint(
        "uq_corporate_actions_event",
        "corporate_actions",
        ["asset_id", "action_type", "ex_date", "source_code"],
    )
