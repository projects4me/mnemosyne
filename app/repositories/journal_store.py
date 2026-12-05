"""The change journal store: the head each repository's last poll saw (`repository_heads`) and the changed paths
between polls (`change_journal`).

Like the other stores, it works on a connection the caller opened and owns the transaction of (unit of work).
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Connection,
    DateTime,
    Identity,
    MetaData,
    String,
    Table,
    Text,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert

from app.domain.journal import ChangeStatus, FileChange, RecordedHead

metadata = MetaData()

repository_heads = Table(
    "repository_heads",
    metadata,
    Column("repository_id", Text, primary_key=True),
    Column("head_commit", Text, nullable=True),
    Column("polled_at", DateTime(timezone=True), nullable=True),
    Column("full_build_requested", Boolean, nullable=False),
    Column("last_error", Text, nullable=True),
    Column("failed_at", DateTime(timezone=True), nullable=True),
)

change_journal = Table(
    "change_journal",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("repository_id", Text, nullable=False),
    Column("from_commit", Text, nullable=False),
    Column("to_commit", Text, nullable=False),
    Column("path", Text, nullable=False),
    Column("status", String(1), nullable=False),
    Column("old_path", Text, nullable=True),
    Column("detected_at", DateTime(timezone=True), nullable=False),
    Column("consumed_by_build", BigInteger, nullable=True),
)


@dataclass(frozen=True)
class JournalEntry:
    """One journaled change, as stored."""

    id: int
    repository_id: str
    from_commit: str
    to_commit: str
    change: FileChange
    detected_at: datetime
    consumed_by_build: int | None


@dataclass(frozen=True)
class PollFailure:
    error: str
    failed_at: datetime


class JournalStore:
    """Records polls and journals changes; reads them back for the build."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def head_of(self, repository_id: str) -> RecordedHead | None:
        """What the last successful poll of the repository saw, or None if none succeeded yet."""
        row = self._connection.execute(
            select(
                repository_heads.c.head_commit, repository_heads.c.polled_at, repository_heads.c.full_build_requested
            ).where(repository_heads.c.repository_id == repository_id, repository_heads.c.head_commit.is_not(None))
        ).one_or_none()
        if row is None:
            return None
        return RecordedHead(row.head_commit, row.polled_at, row.full_build_requested)

    def last_failure(self, repository_id: str) -> PollFailure | None:
        row = self._connection.execute(
            select(repository_heads.c.last_error, repository_heads.c.failed_at).where(
                repository_heads.c.repository_id == repository_id, repository_heads.c.last_error.is_not(None)
            )
        ).one_or_none()
        return None if row is None else PollFailure(row.last_error, row.failed_at)

    def record_head(self, repository_id: str, head_commit: str, polled_at: datetime, request_full_build: bool) -> None:
        """Records a successful poll; a full build already requested stays requested until a build clears it."""
        statement = insert(repository_heads).values(
            repository_id=repository_id,
            head_commit=head_commit,
            polled_at=polled_at,
            full_build_requested=request_full_build,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[repository_heads.c.repository_id],
            set_={
                "head_commit": head_commit,
                "polled_at": polled_at,
                "full_build_requested": or_(repository_heads.c.full_build_requested, literal(request_full_build)),
                "last_error": None,
                "failed_at": None,
            },
        )
        self._connection.execute(statement)

    def record_failure(self, repository_id: str, error: str, failed_at: datetime) -> None:
        """Records a failed poll; the last head seen stays as it was."""
        statement = insert(repository_heads).values(
            repository_id=repository_id, full_build_requested=False, last_error=error, failed_at=failed_at
        )
        statement = statement.on_conflict_do_update(
            index_elements=[repository_heads.c.repository_id], set_={"last_error": error, "failed_at": failed_at}
        )
        self._connection.execute(statement)

    def append(
        self,
        repository_id: str,
        from_commit: str,
        to_commit: str,
        changes: Sequence[FileChange],
        detected_at: datetime,
    ) -> None:
        if not changes:
            return
        self._connection.execute(
            change_journal.insert(),
            [
                {
                    "repository_id": repository_id,
                    "from_commit": from_commit,
                    "to_commit": to_commit,
                    "path": change.path,
                    "status": change.status.value,
                    "old_path": change.old_path,
                    "detected_at": detected_at,
                }
                for change in changes
            ],
        )

    def entries(self, repository_id: str, pending_only: bool = True) -> list[JournalEntry]:
        """The repository's journal in the order it was written; by default only what no build consumed yet."""
        query = select(change_journal).where(change_journal.c.repository_id == repository_id)
        if pending_only:
            query = query.where(change_journal.c.consumed_by_build.is_(None))
        rows = self._connection.execute(query.order_by(change_journal.c.id)).all()
        return [
            JournalEntry(
                row.id,
                row.repository_id,
                row.from_commit,
                row.to_commit,
                FileChange(ChangeStatus(row.status), row.path, row.old_path),
                row.detected_at,
                row.consumed_by_build,
            )
            for row in rows
        ]

    def repositories_with_pending(self, repository_ids: Collection[str]) -> frozenset[str]:
        """The given repositories that have a journaled change no build consumed yet."""
        if not repository_ids:
            return frozenset()
        rows = self._connection.execute(
            select(change_journal.c.repository_id)
            .where(
                change_journal.c.consumed_by_build.is_(None),
                change_journal.c.repository_id.in_(list(repository_ids)),
            )
            .distinct()
        )
        return frozenset(row.repository_id for row in rows)

    def mark_consumed(self, entry_ids: Sequence[int], build_id: int) -> None:
        """Records that `build_id` consumed the given entries; an entry already consumed keeps its build."""
        if not entry_ids:
            return
        self._connection.execute(
            update(change_journal)
            .where(change_journal.c.id.in_(entry_ids), change_journal.c.consumed_by_build.is_(None))
            .values(consumed_by_build=build_id)
        )

    def clear_full_build_request(self, repository_id: str) -> None:
        """A full rebuild ran: the request the poller made is answered."""
        self._connection.execute(
            update(repository_heads)
            .where(repository_heads.c.repository_id == repository_id)
            .values(full_build_requested=False)
        )
