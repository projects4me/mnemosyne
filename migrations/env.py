"""Alembic environment: the database URL comes from the caller (tests) or the service settings."""

from alembic import context
from sqlalchemy import create_engine

from app.config import Settings

config = context.config


def _database_url() -> str:
    url = config.get_main_option("sqlalchemy.url") or Settings().database_url
    if not url:
        raise RuntimeError("Set DATABASE_URL (or MNEMOSYNE_DATABASE_URL) to run migrations")
    return url


def run_migrations_online() -> None:
    engine = create_engine(_database_url())
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run_migrations_online()
