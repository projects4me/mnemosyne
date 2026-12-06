"""Value types of the Gaia source store (D-010): what is stored of a record and how a sync changed it."""

from dataclasses import dataclass
from enum import StrEnum


class SourceChange(StrEnum):
    """What the journal says happened to a source: it appeared (or came back), its content changed, it left."""

    CREATED = "created"
    UPDATED = "updated"
    DELETED = "deleted"


@dataclass(frozen=True)
class StoredSource:
    """What the store keeps of one source that decides whether a new read changed anything."""

    project_id: str
    content_hash: str
    date_modified: str
    deleted: bool


@dataclass(frozen=True)
class SourceSyncReport:
    """What one sync did, per kind of change, and how many projects were purged."""

    created: int = 0
    updated: int = 0
    deleted: int = 0
    purged_projects: int = 0


@dataclass(frozen=True)
class SourceRecord:
    """One live source of the copy as a claim build reads it: its key, project, parent and text per field."""

    type: str
    gaia_id: str
    project_id: str
    parent_id: str | None
    fields: dict[str, str | None]


@dataclass(frozen=True)
class SourceJournalEntry:
    """One journaled change of a source no claim build consumed yet."""

    id: int
    type: str
    gaia_id: str


@dataclass(frozen=True, order=True)
class RecordKey:
    """A source row of the copy: its type (issue, comment, doc, doccontent) and Gaia id; Gaia claims are kept
    under the row they were read from."""

    type: str
    gaia_id: str
