"""The SQL view of the index that GET /conflicts reads: the stores on one connection, in one read-only transaction."""

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime

from sqlalchemy import Connection, Engine

from app.domain.facts import Fact
from app.repositories.claim_store import ClaimStore, StoredClaim
from app.repositories.fact_store import Build, FactStore
from app.repositories.journal_store import JournalStore
from app.repositories.registry_store import RegistryStore
from app.repositories.source_store import SourceStore


class SqlConflictsView:
    """The fact, claim, source, journal and registry stores behind the ConflictsView of the conflicts service."""

    def __init__(self, connection: Connection) -> None:
        self._facts = FactStore(connection)
        self._claims = ClaimStore(connection)
        self._sources = SourceStore(connection)
        self._journal = JournalStore(connection)
        self._registry = RegistryStore(connection)

    @property
    def registry(self) -> RegistryStore:
        return self._registry

    def ai_enabled_among(self, project_ids: Iterable[str]) -> frozenset[str]:
        return self._sources.ai_enabled_among(project_ids)

    def facts_of_model(self, model: str, repository_ids: Collection[str]) -> list[Fact]:
        return self._facts.facts_of_model(model, repository_ids)

    def visible_claims(
        self,
        model: str,
        project_ids: Mapping[str, Collection[str]],
        fields: Mapping[str, Collection[str]],
        repository_ids: Collection[str],
    ) -> list[StoredClaim]:
        return self._claims.visible_claims(model, project_ids, fields, repository_ids)

    def gaia_built_at(self) -> datetime | None:
        return self._claims.last_successful_build_at()

    def gaia_last_build_failed(self) -> bool:
        return self._claims.last_build_failed()

    def gaia_sources_pending(self) -> bool:
        return self._sources.has_pending_changes()

    def latest_successful_builds(self, repository_ids: Collection[str]) -> dict[str, Build]:
        return self._facts.latest_successful_builds(repository_ids)

    def repositories_with_failed_last_build(self, repository_ids: Collection[str]) -> frozenset[str]:
        return self._facts.repositories_with_failed_last_build(repository_ids)

    def repositories_with_pending(self, repository_ids: Collection[str]) -> frozenset[str]:
        return self._journal.repositories_with_pending(repository_ids)


def sql_conflicts_views(engine: Engine) -> Callable[[], AbstractContextManager[SqlConflictsView]]:
    """An opener of views on `engine`; each view is a transaction that ends when its block does."""

    @contextmanager
    def open_view() -> Iterator[SqlConflictsView]:
        with engine.begin() as connection:
            yield SqlConflictsView(connection)

    return open_view
