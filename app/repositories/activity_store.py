"""Read side of the scheduler: when each repository was last polled and last built."""

from sqlalchemy import Connection, Engine, select

from app.domain.activity import RepositoryActivity
from app.repositories.fact_tables import builds
from app.repositories.journal_store import repository_heads
from app.repositories.registry_store import repositories


class ActivityStore:
    """Reads the poll state and the build log on a connection the caller owns the transaction of."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def activity(self) -> list[RepositoryActivity]:
        """One entry per registered repository, ordered by id."""
        ids = self._connection.execute(select(repositories.c.id).order_by(repositories.c.id)).scalars().all()
        heads = {
            row.repository_id: row
            for row in self._connection.execute(
                select(
                    repository_heads.c.repository_id,
                    repository_heads.c.polled_at,
                    repository_heads.c.last_error,
                    repository_heads.c.full_build_requested,
                )
            )
        }
        latest = {
            row.repository_id: row
            for row in self._connection.execute(
                select(builds.c.repository_id, builds.c.started_at, builds.c.status)
                .distinct(builds.c.repository_id)
                .order_by(builds.c.repository_id, builds.c.started_at.desc(), builds.c.id.desc())
            )
        }
        result = []
        for repository_id in ids:
            head, build = heads.get(repository_id), latest.get(repository_id)
            result.append(
                RepositoryActivity(
                    repository_id,
                    last_polled_at=None if head is None else head.polled_at,
                    last_poll_error=None if head is None else head.last_error,
                    last_build_at=None if build is None else build.started_at,
                    last_build_status=None if build is None else build.status,
                    full_build_requested=False if head is None else head.full_build_requested,
                )
            )
        return result


class SqlActivityReader:
    """Reads the activity in its own short transaction, for callers that hold no connection (/health)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def activity(self) -> list[RepositoryActivity]:
        with self._engine.connect() as connection:
            return ActivityStore(connection).activity()
