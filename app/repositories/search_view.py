"""The SQL view of the index that GET /search reads: the stores on one connection, in one read-only transaction."""

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime

from sqlalchemy import Connection, Engine

from app.repositories.claim_store import ClaimStore
from app.repositories.search_store import Candidate, RecordInfo, RecordRef, SearchStore
from app.repositories.source_store import SourceStore


class SqlSearchView:
    """The search, claim (for the Gaia build times) and source stores behind the SearchView of the search service."""

    def __init__(self, connection: Connection) -> None:
        self._search = SearchStore(connection)
        self._claims = ClaimStore(connection)
        self._sources = SourceStore(connection)

    def ai_enabled_among(self, project_ids: Iterable[str]) -> frozenset[str]:
        return self._sources.ai_enabled_among(project_ids)

    def keyword_candidates(
        self,
        query: str,
        project_ids: Mapping[str, Collection[str]],
        fields: Mapping[str, Collection[str]],
        limit: int,
    ) -> list[Candidate]:
        return self._search.keyword_candidates(query, project_ids, fields, limit)

    def vector_candidates(
        self,
        vector: Sequence[float],
        model_name: str,
        project_ids: Mapping[str, Collection[str]],
        fields: Mapping[str, Collection[str]],
        limit: int,
    ) -> list[Candidate]:
        return self._search.vector_candidates(vector, model_name, project_ids, fields, limit)

    def record_info(self, records: Collection[RecordRef]) -> dict[RecordRef, RecordInfo]:
        return self._search.record_info(records)

    def gaia_built_at(self) -> datetime | None:
        return self._claims.last_successful_build_at()

    def gaia_last_build_failed(self) -> bool:
        return self._claims.last_build_failed()

    def gaia_sources_pending(self) -> bool:
        return self._sources.has_pending_changes()


def sql_search_views(engine: Engine) -> Callable[[], AbstractContextManager[SqlSearchView]]:
    """An opener of views on `engine`; each view is a transaction that ends when its block does."""

    @contextmanager
    def open_view() -> Iterator[SqlSearchView]:
        with engine.begin() as connection:
            yield SqlSearchView(connection)

    return open_view
