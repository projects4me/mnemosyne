"""The SQL view of the index that GET /facts reads: the stores on one connection, in one read-only transaction."""

from collections.abc import Callable, Collection, Iterator
from contextlib import AbstractContextManager, contextmanager

from sqlalchemy import Connection, Engine

from app.domain.candidate_rule import CandidateRule
from app.domain.conventions import Convention
from app.domain.facts import Fact
from app.repositories.candidate_rule_store import CandidateRuleStore
from app.repositories.fact_store import Build, FactStore
from app.repositories.journal_store import JournalStore
from app.repositories.registry_store import RegistryStore


class SqlFactsView:
    """The fact, journal and registry stores behind the FactsView interface of the facts service."""

    def __init__(self, connection: Connection) -> None:
        self._facts = FactStore(connection)
        self._journal = JournalStore(connection)
        self._rules = CandidateRuleStore(connection)
        self._registry = RegistryStore(connection)

    @property
    def registry(self) -> RegistryStore:
        return self._registry

    def facts_about(self, subject: str, repository_ids: Collection[str]) -> list[Fact]:
        return self._facts.facts_about(subject, repository_ids)

    def conventions_of(self, repository_ids: Collection[str]) -> list[Convention]:
        return self._facts.conventions_of(repository_ids)

    def candidate_rules(self, project_ids: Collection[str], limit: int) -> list[CandidateRule]:
        return self._rules.for_projects(project_ids, limit)

    def latest_successful_builds(self, repository_ids: Collection[str]) -> dict[str, Build]:
        return self._facts.latest_successful_builds(repository_ids)

    def repositories_with_failed_last_build(self, repository_ids: Collection[str]) -> frozenset[str]:
        return self._facts.repositories_with_failed_last_build(repository_ids)

    def repositories_with_pending(self, repository_ids: Collection[str]) -> frozenset[str]:
        return self._journal.repositories_with_pending(repository_ids)


def sql_facts_views(engine: Engine) -> Callable[[], AbstractContextManager[SqlFactsView]]:
    """An opener of views on `engine`; each view is a transaction that ends when its block does."""

    @contextmanager
    def open_view() -> Iterator[SqlFactsView]:
        with engine.begin() as connection:
            yield SqlFactsView(connection)

    return open_view
