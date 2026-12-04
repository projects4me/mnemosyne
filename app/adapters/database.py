"""Gateway to Postgres: the engine factory (SQLAlchemy Core, psycopg 3) and a reachability probe."""

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError


def create_db_engine(database_url: str) -> Engine:
    """An engine for `database_url`; connections are checked before use so stale ones are replaced."""
    url = make_url(database_url)
    # A black-holed host would otherwise block /health for the OS TCP timeout (libpq option, Postgres only).
    connect_args = {"connect_timeout": 3} if url.get_backend_name() == "postgresql" else {}
    return create_engine(url, pool_pre_ping=True, connect_args=connect_args)


class SqlDatabaseProbe:
    """Answers whether the database accepts a trivial query."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def is_reachable(self) -> bool:
        try:
            with self._engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return False
        return True
