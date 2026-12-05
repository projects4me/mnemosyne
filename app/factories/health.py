"""Builds the health use case with the database probe the settings call for."""

from app.adapters.database import SqlDatabaseProbe, create_db_engine
from app.config import Settings
from app.repositories.activity_store import SqlActivityReader
from app.services.health_check import HealthCheck, IdentityStatus


def build_health_check(settings: Settings, identity: IdentityStatus | None = None) -> HealthCheck:
    if settings.database_url is None:
        return HealthCheck(None, identity=identity)
    engine = create_db_engine(settings.database_url)
    return HealthCheck(SqlDatabaseProbe(engine), SqlActivityReader(engine), identity)
