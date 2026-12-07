"""Use case: search the Gaia sources the caller sees by keyword and by meaning, fused by reciprocal rank
(docs/contract.md, GET /search; decisions D-011, D-015).

Visibility is applied in the SQL of both candidate lists, before ranking and before the limit, so a hidden record never
appears and never takes the place of a visible one. When there is no embedder, or it fails on the query, the answer is
keyword-only and says so.
"""

import html
import logging
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol

from app.adapters.base_embedder import Embedder, EmbedderError
from app.repositories.search_store import Candidate, RecordInfo, RecordRef
from app.services.access import Caller
from app.services.index_freshness import GaiaIndexInfo, GaiaIndexSource, describe_gaia_index
from app.services.source_access import AiProjectReader, SourceScope, visible_source_scope

logger = logging.getLogger(__name__)

SOURCE_TYPES = ("issue", "comment", "doc")
RRF_K = 60
MAX_QUERY_CHARS = 500
SNIPPET_CHARS = 240
DEFAULT_LIMIT = 20
_POOL_FACTOR = 3  # candidates read per list for each hit asked for, so fusion has something to reorder


class EmptyQuery(Exception):
    """The query is empty after trimming."""


class InvalidSearch(Exception):
    """A parameter is out of range or unknown; the message is shown to the caller."""


class SearchMode(StrEnum):
    HYBRID = "hybrid"
    KEYWORD = "keyword"


class SearchView(AiProjectReader, GaiaIndexSource, Protocol):
    """Everything the use case reads, from one consistent view of the index (the SQL one is a transaction)."""

    def keyword_candidates(
        self,
        query: str,
        project_ids: Mapping[str, Collection[str]],
        fields: Mapping[str, Collection[str]],
        limit: int,
    ) -> list[Candidate]: ...

    def vector_candidates(
        self,
        vector: Sequence[float],
        model_name: str,
        project_ids: Mapping[str, Collection[str]],
        fields: Mapping[str, Collection[str]],
        limit: int,
    ) -> list[Candidate]: ...

    def record_info(self, records: Collection[RecordRef]) -> dict[RecordRef, RecordInfo]: ...


SearchViewOpener = Callable[[], AbstractContextManager[SearchView]]


@dataclass(frozen=True)
class SearchHit:
    source_type: str
    source_id: str
    project_id: str
    field: str
    title: str | None
    snippet: str
    score: float
    indexed_at: datetime


@dataclass(frozen=True)
class SearchAnswer:
    query: str
    mode: SearchMode
    hits: tuple[SearchHit, ...]
    gaia: GaiaIndexInfo | None

    @property
    def stale(self) -> bool:
        return self.gaia is not None and self.gaia.stale


def snippet_of(text: str) -> str:
    """Plain text of at most SNIPPET_CHARS characters: tags dropped, entities decoded, white space collapsed."""
    plain = " ".join(html.unescape(re.sub(r"<[^>]*>", " ", text)).split())
    return plain if len(plain) <= SNIPPET_CHARS else plain[: SNIPPET_CHARS - 1].rstrip() + "…"


def fuse(*lists: Sequence[Candidate]) -> list[tuple[Candidate, float]]:
    """Reciprocal rank fusion over records: the score is the sum of 1 / (RRF_K + rank) over the lists a record is in;
    the chunk shown is the one from the first list it is in. Equal scores keep the order of first appearance."""
    scores: dict[RecordRef, float] = {}
    shown: dict[RecordRef, Candidate] = {}
    for ranked in lists:
        for rank, candidate in enumerate(ranked, start=1):
            scores[candidate.record] = scores.get(candidate.record, 0.0) + 1.0 / (RRF_K + rank)
            shown.setdefault(candidate.record, candidate)
    return sorted(((shown[record], score) for record, score in scores.items()), key=lambda pair: -pair[1])


class SearchService:
    def __init__(
        self,
        open_view: SearchViewOpener,
        embedder: Embedder | None,
        max_limit: int,
        stale_after: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._open_view = open_view
        self._embedder = embedder
        self._max_limit = max_limit
        self._stale_after = stale_after
        self._clock = clock

    def search(self, caller: Caller, query: str, types: Sequence[str] | None, limit: int | None) -> SearchAnswer:
        text = query.strip()
        if not text:
            raise EmptyQuery("The query is empty.")
        if len(text) > MAX_QUERY_CHARS:
            raise InvalidSearch(f"The query is at most {MAX_QUERY_CHARS} characters.")
        wanted = _types_of(types)
        size = DEFAULT_LIMIT if limit is None else limit
        if not 1 <= size <= self._max_limit:
            raise InvalidSearch(f"The limit is between 1 and {self._max_limit}.")
        vector = self._query_vector(text)
        mode = SearchMode.HYBRID if vector is not None else SearchMode.KEYWORD
        with self._open_view() as view:
            gaia = describe_gaia_index(view, self._stale_after, self._clock())
            scope = visible_source_scope(caller, view)
            project_ids = {source: scope.project_ids[source] for source in wanted if source in scope.project_ids}
            fields = {source: scope.fields[source] for source in wanted if source in scope.fields}
            if not fields:
                return SearchAnswer(text, mode, (), gaia)
            pool = size * _POOL_FACTOR
            lists = [view.keyword_candidates(text, project_ids, fields, pool)]
            if vector is not None and self._embedder is not None:
                lists.append(view.vector_candidates(vector, self._embedder.model_name, project_ids, fields, pool))
            top = fuse(*lists)[:size]
            info = view.record_info({candidate.record for candidate, _ in top})
        hits = tuple(_hit(candidate, score, info, scope) for candidate, score in top if candidate.record in info)
        return SearchAnswer(text, mode, hits, gaia)

    def _query_vector(self, text: str) -> list[float] | None:
        if self._embedder is None:
            return None
        try:
            return self._embedder.embed_query(text)
        except EmbedderError as error:
            logger.warning("Embedding a search query failed, keyword search only: %s", error)
            return None


def _types_of(types: Sequence[str] | None) -> tuple[str, ...]:
    if types is None:
        return SOURCE_TYPES
    unknown = [name for name in types if name not in SOURCE_TYPES]
    if unknown or not types:
        raise InvalidSearch("types is a comma-separated subset of issue, comment, doc.")
    return tuple(dict.fromkeys(types))


def _title_readable(candidate: Candidate, scope: SourceScope) -> bool:
    """A title comes from the issue subject or the doc title: shown only when that field is readable too."""
    if candidate.source_type == "doc":
        return scope.allows("doc", candidate.project_id, "title")
    return scope.allows("issue", candidate.project_id, "subject")


def _hit(candidate: Candidate, score: float, info: Mapping[RecordRef, RecordInfo], scope: SourceScope) -> SearchHit:
    record = info[candidate.record]
    title = record.title if _title_readable(candidate, scope) else None
    return SearchHit(
        candidate.source_type,
        candidate.source_id,
        candidate.project_id,
        candidate.field,
        title,
        snippet_of(candidate.text),
        score,
        record.indexed_at,
    )
