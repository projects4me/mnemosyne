"""Integration tests against a real Postgres with pgvector (marker `integration`, added by tests/conftest.py)."""

import pytest
from alembic import command
from sqlalchemy import Connection, create_engine, text

from app.adapters.database import SqlDatabaseProbe, create_db_engine
from tests.conftest import alembic_config

EXTENSION_QUERY = text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")


def test_the_vector_extension_exists_after_migrating(db_connection: Connection) -> None:
    assert db_connection.execute(EXTENSION_QUERY).scalar_one() == 1


def test_migrations_upgrade_from_empty_and_downgrade_to_empty(scratch_database_url: str) -> None:
    config = alembic_config(scratch_database_url)
    engine = create_engine(scratch_database_url)

    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.execute(EXTENSION_QUERY).scalar_one() == 1

    command.downgrade(config, "base")
    with engine.connect() as connection:
        assert connection.execute(EXTENSION_QUERY).scalar_one() == 0
        assert connection.execute(text("SELECT count(*) FROM alembic_version")).scalar_one() == 0
    engine.dispose()


@pytest.fixture
def probe_table(migrated_engine: object, db_connection: Connection) -> Connection:
    # DDL is transactional in Postgres, so the table vanishes with the rollback too.
    db_connection.execute(text("CREATE TABLE isolation_probe (id int PRIMARY KEY, who text)"))
    return db_connection


@pytest.mark.parametrize("who", ["first", "second"])
def test_tests_writing_the_same_row_do_not_see_each_other(probe_table: Connection, who: str) -> None:
    assert probe_table.execute(text("SELECT count(*) FROM isolation_probe")).scalar_one() == 0

    probe_table.execute(text("INSERT INTO isolation_probe VALUES (1, :who)"), {"who": who})

    assert probe_table.execute(text("SELECT who FROM isolation_probe WHERE id = 1")).scalar_one() == who


def test_writes_are_rolled_back_between_tests(migrated_engine: object, db_connection: Connection) -> None:
    db_connection.execute(text("CREATE TABLE IF NOT EXISTS leak_probe (id int PRIMARY KEY)"))
    db_connection.execute(text("INSERT INTO leak_probe VALUES (1)"))


def test_nothing_leaked_from_the_previous_test(db_connection: Connection) -> None:
    assert db_connection.execute(text("SELECT to_regclass('leak_probe')")).scalar_one() is None


def test_the_engine_factory_connects_and_the_probe_reports_reachable(scratch_database_url: str) -> None:
    engine = create_db_engine(scratch_database_url)

    assert SqlDatabaseProbe(engine).is_reachable() is True
    engine.dispose()
