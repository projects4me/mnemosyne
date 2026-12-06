"""The Gaia source store: the copy of issues, comments, docs and doc contents (`gaia_sources`), the read cursor per
type (`gaia_cursors`), the projects the copy covers (`gaia_source_projects`) and the journal of real content
changes (`source_journal`).

Like the other stores, it works on a connection the caller opened and owns the transaction of (unit of work).
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Connection,
    DateTime,
    Identity,
    MetaData,
    Row,
    Table,
    Text,
    bindparam,
    delete,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert

from app.adapters.gaia_gateway import ChangeCursor
from app.domain.sources import SourceChange, SourceJournalEntry, SourceRecord, StoredSource

metadata = MetaData()

gaia_sources = Table(
    "gaia_sources",
    metadata,
    Column("type", Text, primary_key=True),
    Column("gaia_id", Text, primary_key=True),
    Column("project_id", Text, nullable=False),
    Column("parent_id", Text, nullable=True),
    Column("title", Text, nullable=True),
    Column("fields", JSONB, nullable=False),
    Column("date_modified", Text, nullable=False),
    Column("deleted", Boolean, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("synced_at", DateTime(timezone=True), nullable=False),
)

gaia_cursors = Table(
    "gaia_cursors",
    metadata,
    Column("type", Text, primary_key=True),
    Column("date_modified", Text, nullable=False),
    Column("gaia_id", Text, nullable=False),
)

gaia_source_projects = Table("gaia_source_projects", metadata, Column("project_id", Text, primary_key=True))

source_journal = Table(
    "source_journal",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("type", Text, nullable=False),
    Column("gaia_id", Text, nullable=False),
    Column("change", Text, nullable=False),
    Column("detected_at", DateTime(timezone=True), nullable=False),
    Column("consumed_by_build", BigInteger, nullable=True),
)


class SourceStore:
    """Reads and writes the source copy; deciding what counts as a change is the sync's job."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def cursor(self, source_type: str) -> ChangeCursor | None:
        row = self._connection.execute(select(gaia_cursors).where(gaia_cursors.c.type == source_type)).one_or_none()
        return None if row is None else ChangeCursor(row.date_modified, row.gaia_id)

    def set_cursor(self, source_type: str, cursor: ChangeCursor) -> None:
        statement = insert(gaia_cursors).values(type=source_type, date_modified=cursor.date_modified, gaia_id=cursor.id)
        self._connection.execute(
            statement.on_conflict_do_update(
                index_elements=[gaia_cursors.c.type],
                set_={"date_modified": cursor.date_modified, "gaia_id": cursor.id},
            )
        )

    def reset_cursors(self) -> None:
        """Forget every cursor: the next read of each type starts from the beginning."""
        self._connection.execute(delete(gaia_cursors))

    def synced_projects(self) -> frozenset[str]:
        return frozenset(self._connection.execute(select(gaia_source_projects.c.project_id)).scalars())

    def add_projects(self, project_ids: Collection[str]) -> None:
        if project_ids:
            self._connection.execute(
                insert(gaia_source_projects).on_conflict_do_nothing(),
                [{"project_id": project_id} for project_id in sorted(project_ids)],
            )

    def get(self, source_type: str, gaia_id: str) -> StoredSource | None:
        row = self._connection.execute(
            select(gaia_sources).where(gaia_sources.c.type == source_type, gaia_sources.c.gaia_id == gaia_id)
        ).one_or_none()
        if row is None:
            return None
        return StoredSource(row.project_id, row.content_hash, row.date_modified, row.deleted)

    def project_of(self, source_type: str, gaia_id: str) -> str | None:
        """The project of a stored, not deleted source; None when it is unknown or deleted."""
        return self._connection.execute(
            select(gaia_sources.c.project_id).where(
                gaia_sources.c.type == source_type,
                gaia_sources.c.gaia_id == gaia_id,
                gaia_sources.c.deleted.is_(False),
            )
        ).scalar_one_or_none()

    def upsert(
        self,
        source_type: str,
        gaia_id: str,
        project_id: str,
        parent_id: str | None,
        title: str | None,
        fields: Mapping[str, str | None],
        date_modified: str,
        content_hash: str,
        synced_at: datetime,
    ) -> None:
        """Stores the source as live (not deleted) with this content."""
        values = {
            "project_id": project_id,
            "parent_id": parent_id,
            "title": title,
            "fields": dict(fields),
            "date_modified": date_modified,
            "deleted": False,
            "content_hash": content_hash,
            "synced_at": synced_at,
        }
        statement = insert(gaia_sources).values(type=source_type, gaia_id=gaia_id, **values)
        self._connection.execute(
            statement.on_conflict_do_update(index_elements=[gaia_sources.c.type, gaia_sources.c.gaia_id], set_=values)
        )

    def touch(self, source_type: str, gaia_id: str, date_modified: str, synced_at: datetime) -> None:
        """Records a newer dateModified of a source whose content did not change."""
        self._connection.execute(
            update(gaia_sources)
            .where(gaia_sources.c.type == source_type, gaia_sources.c.gaia_id == gaia_id)
            .values(date_modified=date_modified, synced_at=synced_at)
        )

    def mark_deleted(self, source_type: str, gaia_id: str, date_modified: str, synced_at: datetime) -> None:
        self._connection.execute(
            update(gaia_sources)
            .where(gaia_sources.c.type == source_type, gaia_sources.c.gaia_id == gaia_id)
            .values(deleted=True, date_modified=date_modified, synced_at=synced_at)
        )

    def purge_projects(self, project_ids: Collection[str], detected_at: datetime) -> None:
        """Drops the projects from the copy: journals a deletion for each live source, then removes the rows."""
        if not project_ids:
            return
        ids = list(project_ids)
        live = self._connection.execute(
            select(gaia_sources.c.type, gaia_sources.c.gaia_id).where(
                gaia_sources.c.project_id.in_(ids), gaia_sources.c.deleted.is_(False)
            )
        ).all()
        for row in live:
            self.journal(row.type, row.gaia_id, SourceChange.DELETED, detected_at)
        self._connection.execute(delete(gaia_sources).where(gaia_sources.c.project_id.in_(ids)))
        self._connection.execute(delete(gaia_source_projects).where(gaia_source_projects.c.project_id.in_(ids)))

    def live_record(self, source_type: str, gaia_id: str) -> SourceRecord | None:
        """The source as a claim build reads it; None when it is unknown, deleted or purged."""
        row = self._connection.execute(
            select(gaia_sources).where(
                gaia_sources.c.type == source_type,
                gaia_sources.c.gaia_id == gaia_id,
                gaia_sources.c.deleted.is_(False),
            )
        ).one_or_none()
        return None if row is None else _record(row)

    def live_records(self) -> list[SourceRecord]:
        """Every source that is not deleted, in (type, id) order."""
        rows = self._connection.execute(
            select(gaia_sources)
            .where(gaia_sources.c.deleted.is_(False))
            .order_by(gaia_sources.c.type, gaia_sources.c.gaia_id)
        )
        return [_record(row) for row in rows]

    def pending_changes(self) -> list[SourceJournalEntry]:
        """The journal entries no claim build consumed yet, oldest first."""
        rows = self._connection.execute(
            select(source_journal.c.id, source_journal.c.type, source_journal.c.gaia_id)
            .where(source_journal.c.consumed_by_build.is_(None))
            .order_by(source_journal.c.id)
        )
        return [SourceJournalEntry(row.id, row.type, row.gaia_id) for row in rows]

    def has_pending_changes(self) -> bool:
        """Whether some journal entry is not consumed by a claim build yet."""
        return (
            self._connection.execute(
                select(source_journal.c.id).where(source_journal.c.consumed_by_build.is_(None)).limit(1)
            ).first()
            is not None
        )

    def ai_enabled_among(self, project_ids: Iterable[str]) -> frozenset[str]:
        """The given projects the copy covers: the ones whose Projectai switch is on (D-010)."""
        wanted = frozenset(project_ids)
        return self.synced_projects() & wanted

    def mark_consumed(self, entry_ids: Sequence[int], build_id: int) -> None:
        if entry_ids:
            self._connection.execute(
                update(source_journal)
                .where(
                    source_journal.c.id.in_(bindparam("entry_ids", expanding=True)),
                    source_journal.c.consumed_by_build.is_(None),
                )
                .values(consumed_by_build=build_id),
                {"entry_ids": list(entry_ids)},
            )

    def journal(self, source_type: str, gaia_id: str, change: SourceChange, detected_at: datetime) -> None:
        self._connection.execute(
            source_journal.insert().values(
                type=source_type, gaia_id=gaia_id, change=change.value, detected_at=detected_at
            )
        )


def _record(row: Row[Any]) -> SourceRecord:
    fields = {str(name): value if isinstance(value, str) else None for name, value in dict(row.fields).items()}
    return SourceRecord(row.type, row.gaia_id, row.project_id, row.parent_id, fields)
