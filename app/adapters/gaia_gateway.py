"""The Gaia interface the services depend on, and the records it returns."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Introspection:
    """What Gaia says about a caller's token."""

    active: bool
    actor_type: str | None = None
    sub: str | None = None
    project_ids: tuple[str, ...] = ()
    # Gaia resource -> the field names the caller may read (D-011). Empty when Gaia sent none: nothing readable.
    readable: Mapping[str, frozenset[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class GaiaRepository:
    id: str
    workspace_id: str | None
    project_id: str | None
    url: str | None
    base_branch: str | None


@dataclass(frozen=True)
class GaiaProject:
    id: str
    workspace_id: str | None


@dataclass(frozen=True)
class ChangeCursor:
    """Where the last read of a resource ended: the dateModified (as Gaia wrote it) and id of its last row."""

    date_modified: str
    id: str


@dataclass(frozen=True)
class ChangedRecord:
    """One issue, comment, doc or doc content row, deleted or not. `fields` holds the text attributes
    (None when Gaia sent no text); `project_id` is None for a comment, whose `parent_id` is its issue."""

    resource: str
    id: str
    project_id: str | None
    parent_id: str | None
    date_modified: str
    deleted: bool
    fields: Mapping[str, str | None]


@dataclass(frozen=True)
class GaiaAiProject:
    """A Projectai row: whether AI is enabled for a project."""

    id: str
    project_id: str
    enabled: bool
    deleted: bool
    date_modified: str


class GaiaGateway(Protocol):
    """What the services need from Gaia; GaiaClient is the HTTP implementation."""

    async def introspect(self, token: str) -> Introspection: ...

    async def list_repositories(self) -> list[GaiaRepository]: ...

    async def list_projects(self) -> list[GaiaProject]: ...

    async def list_changed(
        self, resource: str, since: ChangeCursor | None = None, overlap_seconds: int = 0
    ) -> list[ChangedRecord]: ...

    async def list_ai_projects(self) -> list[GaiaAiProject]: ...
