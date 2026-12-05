"""Builds the health use case with the database probe the settings call for."""

from app.adapters.database import SqlDatabaseProbe, create_db_engine
from app.config import Settings
from app.repositories.activity_store import SqlActivityReader
from app.services.health_check import HealthCheck


def build_health_check(settings: Settings) -> HealthCheck:
    if settings.database_url is None:
        return HealthCheck(None)
    engine = create_db_engine(settings.database_url)
    return HealthCheck(SqlDatabaseProbe(engine), SqlActivityReader(engine))
