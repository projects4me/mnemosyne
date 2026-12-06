"""Use case: keep a local copy of the Gaia sources the build reads, and journal what really changed (D-010).

Each run reads the Projectai rows first: a project no longer AI-enabled is purged (a deletion is journaled for each
of its live sources), and a newly enabled one makes every cursor start over so its older rows are read too. Then, for
issues, docs, doc contents and comments (in that order, so a comment finds its issue), it reads the rows changed since
the type's cursor and applies them in batches, one transaction per batch that also moves the cursor. A crash between
batches resumes from the last committed cursor; the overlap window re-reads rows at the cursor's timestamp, and the
content hash keeps those from being journaled twice. Only a real content change is journaled.
"""

import hashlib
import json
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Protocol

from app.adapters.gaia_gateway import ChangeCursor, ChangedRecord, GaiaGateway
from app.domain.sources import SourceChange, SourceSyncReport, StoredSource
from app.services.registry_sync import utc_now

logger = logging.getLogger(__name__)

# Read order: a comment's project is the one of its issue, so issues come first.
SOURCE_TYPES = ("issue", "doc", "doccontent", "comment")
_TITLE_FIELDS = {"issue": "subject", "doc": "title"}
_PARENT_TYPES = {"comment": "issue", "doccontent": "doc"}
BATCH_SIZE = 200


class SourceWriter(Protocol):
    """Where the copy is written; SourceStore is the Postgres implementation."""

    def cursor(self, source_type: str) -> ChangeCursor | None: ...

    def set_cursor(self, source_type: str, cursor: ChangeCursor) -> None: ...

    def reset_cursors(self) -> None: ...

    def synced_projects(self) -> frozenset[str]: ...

    def add_projects(self, project_ids: frozenset[str]) -> None: ...

    def get(self, source_type: str, gaia_id: str) -> StoredSource | None: ...

    def project_of(self, source_type: str, gaia_id: str) -> str | None: ...

    def upsert(
        self,
        source_type: str,
        gaia_id: str,
        project_id: str,
        parent_id: str | None,
        title: str | None,
        fields: dict[str, str | None],
        date_modified: str,
        content_hash: str,
        synced_at: datetime,
    ) -> None: ...

    def touch(self, source_type: str, gaia_id: str, date_modified: str, synced_at: datetime) -> None: ...

    def mark_deleted(self, source_type: str, gaia_id: str, date_modified: str, synced_at: datetime) -> None: ...

    def purge_projects(self, project_ids: frozenset[str], detected_at: datetime) -> None: ...

    def journal(self, source_type: str, gaia_id: str, change: SourceChange, detected_at: datetime) -> None: ...


class SourceSync:
    """Reads the changed Gaia records and applies them to the copy."""

    def __init__(
        self,
        gateway: GaiaGateway,
        overlap_seconds: int = 2,
        clock: Callable[[], datetime] = utc_now,
        batch_size: int = BATCH_SIZE,
    ) -> None:
        self._gateway = gateway
        self._overlap_seconds = overlap_seconds
        self._clock = clock
        self._batch_size = batch_size

    async def run(self, begin: Callable[[], AbstractContextManager[SourceWriter]]) -> SourceSyncReport:
        """`begin` opens one transaction with the store. Any Gaia failure is raised as is; what earlier batches
        committed stays, and the next run continues from there."""
        enabled = await self._enabled_projects()
        purged = self._align_projects(begin, enabled)
        counts = {change: 0 for change in SourceChange}
        for source_type in SOURCE_TYPES:
            since = self._cursor(begin, source_type)
            records = await self._gateway.list_changed(source_type, since, self._overlap_seconds)
            for start in range(0, len(records), self._batch_size):
                self._apply_batch(begin, source_type, records[start : start + self._batch_size], enabled, counts)
        report = SourceSyncReport(
            counts[SourceChange.CREATED], counts[SourceChange.UPDATED], counts[SourceChange.DELETED], purged
        )
        logger.info(
            "Synced the Gaia sources: %d created, %d updated, %d deleted, %d project(s) purged",
            report.created,
            report.updated,
            report.deleted,
            report.purged_projects,
        )
        return report

    async def _enabled_projects(self) -> frozenset[str]:
        """The projects whose latest live Projectai row says enabled; a project without one is disabled."""
        latest: dict[str, tuple[str, bool]] = {}
        for row in await self._gateway.list_ai_projects():
            if row.deleted:
                continue
            if row.project_id not in latest or row.date_modified >= latest[row.project_id][0]:
                latest[row.project_id] = (row.date_modified, row.enabled)
        return frozenset(project for project, (_, enabled) in latest.items() if enabled)

    def _align_projects(
        self, begin: Callable[[], AbstractContextManager[SourceWriter]], enabled: frozenset[str]
    ) -> int:
        with begin() as store:
            synced = store.synced_projects()
            removed, added = synced - enabled, enabled - synced
            store.purge_projects(removed, self._clock())
            store.add_projects(added)
            if added:
                store.reset_cursors()
        return len(removed)

    @staticmethod
    def _cursor(begin: Callable[[], AbstractContextManager[SourceWriter]], source_type: str) -> ChangeCursor | None:
        with begin() as store:
            return store.cursor(source_type)

    def _apply_batch(
        self,
        begin: Callable[[], AbstractContextManager[SourceWriter]],
        source_type: str,
        batch: list[ChangedRecord],
        enabled: frozenset[str],
        counts: dict[SourceChange, int],
    ) -> None:
        now = self._clock()
        with begin() as store:
            for record in batch:
                change = self._apply(store, source_type, record, enabled, now)
                if change is not None:
                    counts[change] += 1
            last = batch[-1]
            current = store.cursor(source_type)
            if current is None or (last.date_modified, last.id) > (current.date_modified, current.id):
                store.set_cursor(source_type, ChangeCursor(last.date_modified, last.id))

    @staticmethod
    def _apply(
        store: SourceWriter, source_type: str, record: ChangedRecord, enabled: frozenset[str], now: datetime
    ) -> SourceChange | None:
        stored = store.get(source_type, record.id)
        project_id = record.project_id
        if project_id is None and stored is not None:
            project_id = stored.project_id
        if project_id is None and source_type in _PARENT_TYPES:
            project_id = store.project_of(_PARENT_TYPES[source_type], record.parent_id or "")
        if project_id is None or project_id not in enabled:
            if stored is not None and not stored.deleted and not (record.deleted and project_id is None):
                # The source left the enabled projects (moved or its project disabled): drop it from the copy.
                store.mark_deleted(source_type, record.id, record.date_modified, now)
                store.journal(source_type, record.id, SourceChange.DELETED, now)
                return SourceChange.DELETED
            return None
        if record.deleted:
            if stored is None or stored.deleted:
                return None
            store.mark_deleted(source_type, record.id, record.date_modified, now)
            store.journal(source_type, record.id, SourceChange.DELETED, now)
            return SourceChange.DELETED
        content_hash = _hash(project_id, record)
        if stored is not None and not stored.deleted and stored.content_hash == content_hash:
            if stored.date_modified != record.date_modified:
                store.touch(source_type, record.id, record.date_modified, now)
            return None
        store.upsert(
            source_type,
            record.id,
            project_id,
            record.parent_id,
            record.fields.get(_TITLE_FIELDS.get(source_type, "")),
            dict(record.fields),
            record.date_modified,
            content_hash,
            now,
        )
        change = SourceChange.UPDATED if stored is not None and not stored.deleted else SourceChange.CREATED
        store.journal(source_type, record.id, change, now)
        return change


def _hash(project_id: str, record: ChangedRecord) -> str:
    """Identifies the content a build would read: the project, the parent and the text of every field."""
    payload = json.dumps([project_id, record.parent_id, sorted(record.fields.items())], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
