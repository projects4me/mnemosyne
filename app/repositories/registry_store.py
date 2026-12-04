"""The repository registry: Mnemosyne's mirror of Gaia's repositories (`repositories`) and projects (`projects`).

Like the credential store, it works on a connection the caller opened and owns the transaction of (unit of work),
so one sync replaces the mirror as a whole or not at all.
"""

from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import Column, Connection, DateTime, MetaData, Table, Text, delete, select
from sqlalchemy.dialects.postgresql import insert

from app.adapters.gaia_gateway import GaiaProject, GaiaRepository
from app.domain.registry import SyncReport

metadata = MetaData()

repositories = Table(
    "repositories",
    metadata,
    Column("id", Text, primary_key=True),
    Column("workspace_id", Text, nullable=True),
    Column("project_id", Text, nullable=True),
    Column("url", Text, nullable=True),
    Column("base_branch", Text, nullable=True),
    Column("synced_at", DateTime(timezone=True), nullable=False),
)

projects = Table(
    "projects",
    metadata,
    Column("id", Text, primary_key=True),
    Column("workspace_id", Text, nullable=True),
    Column("synced_at", DateTime(timezone=True), nullable=False),
)


class RegistryStore:
    """Reads and replaces the mirror of Gaia's repositories and projects."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def list_repositories(self) -> list[GaiaRepository]:
        rows = self._connection.execute(
            select(
                repositories.c.id,
                repositories.c.workspace_id,
                repositories.c.project_id,
                repositories.c.url,
                repositories.c.base_branch,
            ).order_by(repositories.c.id)
        ).all()
        return [GaiaRepository(row.id, row.workspace_id, row.project_id, row.url, row.base_branch) for row in rows]

    def workspaces_of(self, project_ids: Iterable[str]) -> frozenset[str]:
        """The workspace ids of the mirrored projects among `project_ids`."""
        wanted = sorted(set(project_ids))
        if not wanted:
            return frozenset()
        found = self._connection.execute(
            select(projects.c.workspace_id).where(projects.c.id.in_(wanted), projects.c.workspace_id.is_not(None))
        ).scalars()
        return frozenset(found)

    def replace_repositories(self, current: Iterable[GaiaRepository], synced_at: datetime) -> SyncReport:
        """Makes the mirror hold exactly `current`; every kept row gets `synced_at`."""
        incoming = {repository.id: repository for repository in current}
        existing = {repository.id: repository for repository in self.list_repositories()}
        added = sorted(incoming.keys() - existing.keys())
        removed = sorted(existing.keys() - incoming.keys())
        changed = sorted(i for i in incoming.keys() & existing.keys() if incoming[i] != existing[i])
        if removed:
            self._connection.execute(delete(repositories).where(repositories.c.id.in_(removed)))
        for repository_id, repository in sorted(incoming.items()):
            values = {
                "workspace_id": repository.workspace_id,
                "project_id": repository.project_id,
                "url": repository.url,
                "base_branch": repository.base_branch,
                "synced_at": synced_at,
            }
            statement = insert(repositories).values(id=repository_id, **values)
            self._connection.execute(statement.on_conflict_do_update(index_elements=[repositories.c.id], set_=values))
        return SyncReport(tuple(added), tuple(changed), tuple(removed))

    def replace_projects(self, current: Iterable[GaiaProject], synced_at: datetime) -> None:
        """Makes the project mirror hold exactly `current`."""
        incoming = {project.id: project for project in current}
        self._connection.execute(delete(projects).where(projects.c.id.not_in(sorted(incoming))))
        for project_id, project in sorted(incoming.items()):
            values = {"workspace_id": project.workspace_id, "synced_at": synced_at}
            statement = insert(projects).values(id=project_id, **values)
            self._connection.execute(statement.on_conflict_do_update(index_elements=[projects.c.id], set_=values))
