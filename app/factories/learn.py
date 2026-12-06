"""Builds the learn use cases from the settings; without a database they are unavailable (None)."""

from sqlalchemy import Engine

from app.config import Settings
from app.repositories.candidate_rule_work import SqlRuleUnitOfWork
from app.repositories.feedback_store import SqlFeedbackWriter
from app.services.candidate_rules_service import CandidateRulesService
from app.services.learn_service import LearnService


def build_learn_service(settings: Settings, engine: Engine | None) -> LearnService | None:
    if engine is None:
        return None
    return LearnService(SqlFeedbackWriter(engine), settings.max_learn_chars)


def build_candidate_rules_service(settings: Settings, engine: Engine | None) -> CandidateRulesService | None:
    if engine is None:
        return None
    return CandidateRulesService(SqlRuleUnitOfWork(engine), settings.learn_min_support)
