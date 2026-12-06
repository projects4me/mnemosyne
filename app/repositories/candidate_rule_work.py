"""One transaction for recomputing a project's candidate rules, under the project's learn advisory lock."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, text

from app.domain.candidate_rule import CandidateRule
from app.domain.feedback import Feedback
from app.repositories.candidate_rule_store import CandidateRuleStore
from app.repositories.feedback_store import FeedbackStore

# The first key of the two-key advisory lock: separates the per-project learn locks from the repository locks.
LEARN_LOCK_NAMESPACE = 0x4C524E  # "LRN"


class SqlRuleWork:
    def __init__(self, connection: Connection) -> None:
        self._feedback = FeedbackStore(connection)
        self._rules = CandidateRuleStore(connection)

    def outcomes(self, project_id: str) -> list[Feedback]:
        return self._feedback.list_project(project_id)

    def replace(self, project_id: str, rules: list[CandidateRule]) -> None:
        self._rules.replace(project_id, rules)


class SqlRuleUnitOfWork:
    """Opens a transaction and waits for the project's lock, so two recomputes of a project run one after another."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def begin(self, project_id: str) -> Iterator[SqlRuleWork]:
        with self._engine.begin() as connection:
            lock(connection, project_id)
            yield SqlRuleWork(connection)


def lock(connection: Connection, project_id: str) -> None:
    connection.execute(
        text("SELECT pg_advisory_xact_lock(:namespace, hashtext(:project_id))"),
        {"namespace": LEARN_LOCK_NAMESPACE, "project_id": project_id},
    )
