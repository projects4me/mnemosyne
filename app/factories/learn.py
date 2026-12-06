"""Builds the learn use case from the settings; without a database the use case is unavailable (None)."""

from sqlalchemy import Engine

from app.config import Settings
from app.repositories.feedback_store import SqlFeedbackWriter
from app.services.learn_service import LearnService


def build_learn_service(settings: Settings, engine: Engine | None) -> LearnService | None:
    if engine is None:
        return None
    return LearnService(SqlFeedbackWriter(engine), settings.max_learn_chars)
