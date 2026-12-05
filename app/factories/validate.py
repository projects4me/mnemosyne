"""Builds the validate use case from the settings; without a database the use case is unavailable (None)."""

from datetime import timedelta

from sqlalchemy import Engine

from app.config import Settings
from app.conventions.roles import load_lexicon
from app.repositories.facts_view import sql_facts_views
from app.services.validate_service import ValidateService


def build_validate_service(settings: Settings, engine: Engine | None) -> ValidateService | None:
    if engine is None:
        return None
    return ValidateService(
        sql_facts_views(engine),
        timedelta(hours=settings.stale_after_hours),
        load_lexicon(),
        settings.max_draft_chars,
    )
