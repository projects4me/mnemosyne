"""The Gaia interface the services depend on, and the records it returns."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Introspection:
    """What Gaia says about a caller's token."""

    active: bool
    actor_type: str | None = None
    sub: str | None = None
    project_ids: tuple[str, ...] = ()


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


class GaiaGateway(Protocol):
    """What the services need from Gaia; GaiaClient is the HTTP implementation."""

    async def introspect(self, token: str) -> Introspection: ...

    async def list_repositories(self) -> list[GaiaRepository]: ...

    async def list_projects(self) -> list[GaiaProject]: ...
