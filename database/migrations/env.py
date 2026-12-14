"""Alembic environment. The URL comes from MIA_DATABASE_URL unless overridden via config.

Tests may set ``sqlalchemy.url`` on the Alembic config to target a different database.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool, text

from mia.config import get_settings
from mia.db import models  # noqa: F401 - registers tables on Base.metadata
from mia.db.base import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _url() -> str:
    return config.get_main_option("sqlalchemy.url") or get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


# Session-level advisory lock: two concurrent upgrades (a deploy and a manual shell, say) queue
# instead of racing. The lock is held on its own connection so it survives the migration's commits.
MIGRATION_LOCK_KEY = 745_120_001


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    lock_conn = engine.connect()
    locked = lock_conn.dialect.name == "postgresql"
    try:
        if locked:
            lock_conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
            lock_conn.commit()
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        if locked:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY})
            lock_conn.commit()
        lock_conn.close()
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
