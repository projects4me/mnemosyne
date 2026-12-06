"""Builds the conflicts use case from the settings; without a database the use case is unavailable (None)."""

from datetime import timedelta

from sqlalchemy import Engine

from app.config import Settings
from app.repositories.conflicts_view import sql_conflicts_views
from app.services.conflicts_service import ConflictsService


def build_conflicts_service(settings: Settings, engine: Engine | None) -> ConflictsService | None:
    if engine is None:
        return None
    return ConflictsService(sql_conflicts_views(engine), timedelta(hours=settings.stale_after_hours))
