"""Builds the facts use case from the settings; without a database the use case is unavailable (None)."""

from datetime import timedelta

from sqlalchemy import Engine

from app.config import Settings
from app.repositories.facts_view import sql_facts_views
from app.services.facts_service import FactsService


def build_facts_service(settings: Settings, engine: Engine | None) -> FactsService | None:
    if engine is None:
        return None
    return FactsService(
        sql_facts_views(engine),
        timedelta(hours=settings.stale_after_hours),
        max_candidate_rules=settings.max_candidate_rules,
    )
