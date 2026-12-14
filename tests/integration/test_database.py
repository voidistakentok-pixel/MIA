"""Requires MIA_TEST_DATABASE_URL pointing at an empty, disposable PostgreSQL database."""

from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from mia.api.app import create_app
from mia.config import Settings
from mia.db.base import Base

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_TABLES = {
    "asset_classes",
    "exchanges",
    "assets",
    "asset_identifiers",
    "data_source_registry",
}


def _alembic(url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "database" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture
def migrated(integration_db_url):
    cfg = _alembic(integration_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield integration_db_url
    command.downgrade(cfg, "base")


def test_upgrade_creates_phase1_tables(migrated):
    engine = create_engine(migrated)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert EXPECTED_TABLES <= tables


def test_downgrade_removes_phase1_tables(integration_db_url):
    cfg = _alembic(integration_db_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    engine = create_engine(integration_db_url)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert not (EXPECTED_TABLES & tables)


def test_models_match_migrations_no_drift(migrated):
    engine = create_engine(migrated)
    try:
        with engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    finally:
        engine.dispose()
    assert diff == [], f"schema drift between models and migrations: {diff}"


def test_asset_unique_constraint_treats_null_exchange_as_equal(migrated):
    engine = create_engine(migrated)
    try:
        with engine.begin() as conn:
            class_id = conn.execute(
                text(
                    "INSERT INTO asset_classes (code, name) VALUES ('equity', 'Equity') "
                    "ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name RETURNING id"
                )
            ).scalar_one()
            insert = text(
                "INSERT INTO assets (asset_class_id, exchange_id, symbol, name, listed_on) "
                "VALUES (:c, NULL, 'ZZZ', 'Z', NULL)"
            )
            conn.execute(insert, {"c": class_id})
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(insert, {"c": class_id})
    finally:
        engine.dispose()


def test_readiness_is_ok_against_real_database(migrated, tmp_path):
    app = create_app(Settings(_env_file=None, database_url=migrated, data_dir=tmp_path / "d"))
    with TestClient(app) as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["checks"] == {"database": "ok", "data_dir": "ok"}
