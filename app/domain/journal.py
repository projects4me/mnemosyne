"""Value types of the change journal (D-006), shared by the git gateway, the poller and the journal store."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ChangeStatus(StrEnum):
    """How a path changed between two commits; a type change (file to symlink) counts as modified."""

    ADDED = "A"
    MODIFIED = "M"
    DELETED = "D"
    RENAMED = "R"


@dataclass(frozen=True)
class FileChange:
    """One changed path; `old_path` is set only for a rename and is the path the file had before."""

    status: ChangeStatus
    path: str
    old_path: str | None = None


@dataclass(frozen=True)
class RecordedHead:
    """What the last successful poll of a repository saw."""

    head_commit: str
    polled_at: datetime
    full_build_requested: bool


class PollStatus(StrEnum):
    """What one poll did for one repository."""

    FIRST_SEEN = "first_seen"  # head recorded, full build requested
    UNCHANGED = "unchanged"  # same head as last time, nothing journaled
    CHANGED = "changed"  # the diff from the last head was journaled
    REWRITTEN = "rewritten"  # the last head is no longer an ancestor (force push): full build requested
    FAILED = "failed"  # fetch failed; recorded, the other repositories still polled


@dataclass(frozen=True)
class PollOutcome:
    repository_id: str
    status: PollStatus
    head_commit: str | None = None
    changes: int = 0
    error: str | None = None


@dataclass(frozen=True)
class PollReport:
    outcomes: tuple[PollOutcome, ...] = ()

    def with_status(self, status: PollStatus) -> tuple[str, ...]:
        """The ids of the repositories whose poll ended with `status`."""
        return tuple(outcome.repository_id for outcome in self.outcomes if outcome.status is status)
