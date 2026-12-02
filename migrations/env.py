"""Alembic environment. Target metadata is app.db.Base (all models imported via app.models).

The connection comes from app.migrate (config.attributes["connection"]) when the app migrates itself,
otherwise an engine is built from app.config.DATABASE_URL. render_as_batch=True so ALTERs work on SQLite.
"""
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app.config import DATABASE_URL
from app.db import Base

config = context.config
target_metadata = Base.metadata

# Only configure logging for CLI use; the app keeps its own logging setup.
if config.config_file_name is not None and "connection" not in config.attributes:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def _configure(connection):
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
        compare_type=True,
    )


def run_migrations_offline():
    url = config.get_main_option("sqlalchemy.url") or DATABASE_URL
    context.configure(url=url, target_metadata=target_metadata, render_as_batch=True,
                      literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    connection = config.attributes.get("connection")
    if connection is not None:
        _configure(connection)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(DATABASE_URL, poolclass=pool.NullPool)
    with engine.connect() as conn:
        _configure(conn)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
