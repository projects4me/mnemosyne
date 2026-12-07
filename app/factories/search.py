"""Builds the search use case from the settings; without a database the use case is unavailable (None)."""

from datetime import timedelta

from sqlalchemy import Engine

from app.config import Settings
from app.factories.claims import build_embedder
from app.repositories.search_view import sql_search_views
from app.services.search_service import SearchService


def build_search_service(settings: Settings, engine: Engine | None) -> SearchService | None:
    if engine is None:
        return None
    return SearchService(
        sql_search_views(engine),
        build_embedder(settings),
        settings.search_max_limit,
        timedelta(hours=settings.stale_after_hours),
    )
