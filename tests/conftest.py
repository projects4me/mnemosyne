"""Database fixtures for integration tests: a migrated database per session, a rollback per test."""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parent.parent
DATABASE_FIXTURES = {"db_connection", "scratch_database_url"}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Tests that use a database fixture are integration tests."""
    for item in items:
        if DATABASE_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.integration)


def alembic_config(url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


@pytest.fixture(scope="session")
def server_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL not set: integration tests need Postgres with pgvector")
    return url


def _create_database(server_url: str) -> tuple[str, str]:
    name = f"mnemosyne_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(server_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    return name, make_url(server_url).set(database=name).render_as_string(hide_password=False)


def _drop_database(server_url: str, name: str) -> None:
    admin = create_engine(server_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def scratch_database_url(server_url: str) -> Iterator[str]:
    """A fresh, empty database on the server; dropped afterwards."""
    name, url = _create_database(server_url)
    try:
        yield url
    finally:
        _drop_database(server_url, name)


@pytest.fixture(scope="session")
def migrated_engine(server_url: str) -> Iterator[Engine]:
    """An engine on a fresh database migrated to head, once per session."""
    name, url = _create_database(server_url)
    engine = create_engine(url)
    try:
        command.upgrade(alembic_config(url), "head")
        yield engine
    finally:
        engine.dispose()
        _drop_database(server_url, name)


@pytest.fixture
def db_connection(migrated_engine: Engine) -> Iterator[Connection]:
    """A connection inside a transaction that is rolled back, so tests never see each other's writes."""
    with migrated_engine.connect() as connection:
        transaction = connection.begin()
        try:
            yield connection
        finally:
            transaction.rollback()
