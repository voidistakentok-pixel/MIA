"""Phase 1 foundation: reference data tables.

Revision ID: 0001_foundation
Revises:
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_foundation"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_DEFAULT = sa.text("gen_random_uuid()")
NOW = sa.text("now()")


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "asset_classes",
        sa.Column("id", sa.Uuid(), server_default=UUID_DEFAULT, nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_asset_classes"),
        sa.UniqueConstraint("code", name="uq_asset_classes_code"),
    )

    op.create_table(
        "exchanges",
        sa.Column("id", sa.Uuid(), server_default=UUID_DEFAULT, nullable=False),
        sa.Column("mic", sa.String(length=4), nullable=False, comment="ISO 10383 MIC code"),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("country_code", sa.String(length=2), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("char_length(mic) = 4", name="ck_exchanges_mic_length"),
        sa.PrimaryKeyConstraint("id", name="pk_exchanges"),
        sa.UniqueConstraint("mic", name="uq_exchanges_mic"),
    )

    op.create_table(
        "data_source_registry",
        sa.Column("id", sa.Uuid(), server_default=UUID_DEFAULT, nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("base_url", sa.String(length=512), nullable=True),
        sa.Column("license_status", sa.String(length=32), nullable=False),
        sa.Column("license_notes", sa.Text(), nullable=True),
        sa.Column("rate_limit_notes", sa.Text(), nullable=True),
        sa.Column(
            "integration_status",
            sa.String(length=16),
            server_default="planned",
            nullable=False,
        ),
        *_timestamps(),
        sa.CheckConstraint(
            "license_status IN ('public_domain', 'public_free_with_terms', 'api_key_required', "
            "'licensed_paid', 'unknown')",
            name="ck_data_source_registry_license_status",
        ),
        sa.CheckConstraint(
            "integration_status IN ('planned', 'implemented', 'disabled')",
            name="ck_data_source_registry_integration_status",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_data_source_registry"),
        sa.UniqueConstraint("code", name="uq_data_source_registry_code"),
    )

    op.create_table(
        "assets",
        sa.Column("id", sa.Uuid(), server_default=UUID_DEFAULT, nullable=False),
        sa.Column("asset_class_id", sa.Uuid(), nullable=False),
        sa.Column("exchange_id", sa.Uuid(), nullable=True),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=True, comment="ISO 4217"),
        sa.Column("status", sa.String(length=16), server_default="unknown", nullable=False),
        sa.Column("listed_on", sa.Date(), nullable=True),
        sa.Column("delisted_on", sa.Date(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('active', 'delisted', 'suspended', 'unknown')",
            name="ck_assets_status",
        ),
        sa.CheckConstraint(
            "delisted_on IS NULL OR listed_on IS NULL OR delisted_on >= listed_on",
            name="ck_assets_listing_order",
        ),
        sa.ForeignKeyConstraint(
            ["asset_class_id"],
            ["asset_classes.id"],
            name="fk_assets_asset_class_id_asset_classes",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["exchange_id"],
            ["exchanges.id"],
            name="fk_assets_exchange_id_exchanges",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_assets"),
        sa.UniqueConstraint(
            "asset_class_id",
            "exchange_id",
            "symbol",
            "listed_on",
            name="uq_assets_listing",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_assets_asset_class_id", "assets", ["asset_class_id"])
    op.create_index("ix_assets_exchange_id", "assets", ["exchange_id"])
    op.create_index("ix_assets_symbol", "assets", ["symbol"])

    op.create_table(
        "asset_identifiers",
        sa.Column("id", sa.Uuid(), server_default=UUID_DEFAULT, nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("id_type", sa.String(length=32), nullable=False),
        sa.Column("id_value", sa.String(length=128), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "id_type IN ('cik', 'cusip', 'isin', 'sedol', 'figi', 'lei', 'provider_symbol')",
            name="ck_asset_identifiers_id_type",
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
            name="ck_asset_identifiers_validity_order",
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name="fk_asset_identifiers_asset_id_assets",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["data_source_registry.id"],
            name="fk_asset_identifiers_source_id_data_source_registry",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_asset_identifiers"),
        sa.UniqueConstraint(
            "id_type", "id_value", "asset_id", "valid_from", name="uq_asset_identifiers_identifier"
        ),
    )
    op.create_index("ix_asset_identifiers_asset_id", "asset_identifiers", ["asset_id"])
    op.create_index("ix_asset_identifiers_id_value", "asset_identifiers", ["id_value"])


def downgrade() -> None:
    op.drop_table("asset_identifiers")
    op.drop_table("assets")
    op.drop_table("data_source_registry")
    op.drop_table("exchanges")
    op.drop_table("asset_classes")
