"""Use case: recompute a project's candidate rules from its stored outcomes (D-014), after each intake.

The rules are recomputed from everything kept, never updated in place, so a failed run is repaired by the next one.
Candidate rules are hints: this is the only writer, and nothing turns them into conventions or facts.
"""

import logging
from contextlib import AbstractContextManager
from typing import Protocol

from app.domain.candidate_rule import CandidateRule
from app.domain.feedback import Feedback
from app.learn.miner import mine

logger = logging.getLogger(__name__)


class RuleWork(Protocol):
    def outcomes(self, project_id: str) -> list[Feedback]: ...

    def replace(self, project_id: str, rules: list[CandidateRule]) -> None: ...


class RuleUnitOfWork(Protocol):
    def begin(self, project_id: str) -> AbstractContextManager[RuleWork]: ...


class CandidateRulesService:
    def __init__(self, unit: RuleUnitOfWork, min_support: int) -> None:
        self._unit = unit
        self._min_support = min_support

    def refresh(self, project_id: str) -> None:
        """Recomputes the project's rules; a failure is logged and left to the next intake to repair."""
        try:
            with self._unit.begin(project_id) as work:
                work.replace(project_id, mine(work.outcomes(project_id), self._min_support))
        except Exception as error:
            # Only the type: a database error's message can carry the suggestion texts it was given.
            logger.error("Recomputing candidate rules failed (%s); the next outcome retries.", type(error).__name__)
