"""The search store: the ranked candidates of GET /search, by keyword and by meaning, and the title and index time of
the records they belong to.

Visibility is part of the SQL of both candidate queries (D-011): a chunk is read only when its source type, field and
project are all in the caller's scope, so a record the caller may not see is neither ranked nor counted toward the
limit. Each query gives at most one candidate per record, its best chunk, so a record with many chunks does not
fill the limit. Like the other stores, it works on a connection the caller opened and owns the transaction of.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Float, and_, bindparam, func, or_, select, tuple_
from sqlalchemy.sql.elements import ColumnElement

from app.domain.chunks import EMBEDDING_DIMENSIONS
from app.repositories.chunk_store import chunks
from app.repositories.source_store import gaia_sources
from app.repositories.vector_type import Vector

RecordRef = tuple[str, str]  # source type, Gaia id of the source record


@dataclass(frozen=True)
class Candidate:
    """The best-ranked chunk of one record for one query."""

    source_type: str
    source_id: str
    project_id: str
    field: str
    text: str

    @property
    def record(self) -> RecordRef:
        return (self.source_type, self.source_id)


@dataclass(frozen=True)
class RecordInfo:
    """What a hit shows besides its chunk: the issue subject or doc title it is under, and when it was indexed."""

    title: str | None
    indexed_at: datetime


class SearchStore:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def keyword_candidates(
        self,
        query: str,
        project_ids: Mapping[str, Collection[str]],
        fields: Mapping[str, Collection[str]],
        limit: int,
    ) -> list[Candidate]:
        """The records whose visible chunks match every word of `query`, best first, at most `limit`."""
        visible = _visible(project_ids, fields)
        if visible is None:
            return []
        tsquery = func.websearch_to_tsquery("english", query)
        rank = func.ts_rank_cd(chunks.c.tsv, tsquery)
        return self._best_per_record(rank, True, and_(visible, chunks.c.tsv.op("@@")(tsquery)), limit)

    def vector_candidates(
        self,
        vector: Sequence[float],
        model_name: str,
        project_ids: Mapping[str, Collection[str]],
        fields: Mapping[str, Collection[str]],
        limit: int,
    ) -> list[Candidate]:
        """The records whose visible chunks are closest to `vector`, nearest first, at most `limit`; only chunks
        embedded by `model_name` count, vectors of another model are not comparable."""
        visible = _visible(project_ids, fields)
        if visible is None:
            return []
        query = bindparam("query_vector", list(vector), type_=Vector(EMBEDDING_DIMENSIONS))
        distance = chunks.c.embedding.op("<=>", return_type=Float)(query)
        condition = and_(visible, chunks.c.embedding.is_not(None), chunks.c.embedding_model == model_name)
        return self._best_per_record(distance, False, condition, limit)

    def record_info(self, records: Collection[RecordRef]) -> dict[RecordRef, RecordInfo]:
        """The title (None when the record has none) and the latest chunk index time of each record."""
        if not records:
            return {}
        wanted = list(records)
        indexed = {
            (row.source_type, row.source_id): row.indexed_at
            for row in self._connection.execute(
                select(chunks.c.source_type, chunks.c.source_id, func.max(chunks.c.indexed_at).label("indexed_at"))
                .where(tuple_(chunks.c.source_type, chunks.c.source_id).in_(wanted))
                .group_by(chunks.c.source_type, chunks.c.source_id)
            )
        }
        titles = self._titles(wanted)
        return {record: RecordInfo(titles.get(record), when) for record, when in indexed.items()}

    def _best_per_record(
        self, rank: ColumnElement[Any], higher_is_better: bool, condition: ColumnElement[bool], limit: int
    ) -> list[Candidate]:
        best = (
            select(
                chunks.c.source_type,
                chunks.c.source_id,
                chunks.c.project_id,
                chunks.c.source_field,
                chunks.c.text,
                rank.label("rank"),
            )
            .where(condition)
            .distinct(chunks.c.source_type, chunks.c.source_id)
            .order_by(
                chunks.c.source_type, chunks.c.source_id, rank.desc() if higher_is_better else rank.asc(), chunks.c.id
            )
            .subquery()
        )
        ranked = self._connection.execute(
            select(best)
            .order_by(
                best.c.rank.desc() if higher_is_better else best.c.rank.asc(), best.c.source_type, best.c.source_id
            )
            .limit(limit)
        )
        return [Candidate(row.source_type, row.source_id, row.project_id, row.source_field, row.text) for row in ranked]

    def _titles(self, records: Sequence[RecordRef]) -> dict[RecordRef, str]:
        """Issue and doc titles by their own row; a comment is titled by the issue it is on."""
        rows = self._connection.execute(
            select(gaia_sources.c.type, gaia_sources.c.gaia_id, gaia_sources.c.title, gaia_sources.c.parent_id).where(
                tuple_(gaia_sources.c.type, gaia_sources.c.gaia_id).in_(records)
            )
        ).all()
        titles = {(row.type, row.gaia_id): row.title for row in rows if row.title}
        parents = {row.parent_id for row in rows if row.type == "comment" and row.parent_id}
        issue_titles = (
            {
                row.gaia_id: row.title
                for row in self._connection.execute(
                    select(gaia_sources.c.gaia_id, gaia_sources.c.title).where(
                        gaia_sources.c.type == "issue", gaia_sources.c.gaia_id.in_(parents)
                    )
                )
                if row.title
            }
            if parents
            else {}
        )
        for row in rows:
            if row.type == "comment" and row.parent_id in issue_titles:
                titles[(row.type, row.gaia_id)] = issue_titles[row.parent_id]
        return titles


def _visible(
    project_ids: Mapping[str, Collection[str]], fields: Mapping[str, Collection[str]]
) -> ColumnElement[bool] | None:
    """The chunks whose source type, field and project are all allowed; None when nothing is."""
    allowed = [
        and_(
            chunks.c.source_type == source_type,
            chunks.c.source_field.in_(list(names)),
            chunks.c.project_id.in_(list(project_ids[source_type])),
        )
        for source_type, names in fields.items()
        if names and project_ids.get(source_type)
    ]
    return or_(*allowed) if allowed else None
