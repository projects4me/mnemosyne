"""The health use case: the running version and whether the database is reachable."""

import logging
from dataclasses import dataclass, field
from typing import Literal, Protocol

from app import __version__
from app.domain.activity import RepositoryActivity

logger = logging.getLogger(__name__)

DatabaseState = Literal["ok", "unavailable", "not_configured"]


class DatabaseProbe(Protocol):
    def is_reachable(self) -> bool: ...


class ActivityReader(Protocol):
    def activity(self) -> list[RepositoryActivity]: ...


@dataclass(frozen=True)
class HealthReport:
    status: Literal["ok", "degraded"]
    version: str
    database: DatabaseState
    repositories: list[RepositoryActivity] = field(default_factory=list)


class HealthCheck:
    def __init__(self, database_probe: DatabaseProbe | None, activity: ActivityReader | None = None) -> None:
        self._database_probe = database_probe
        self._activity = activity

    def report(self) -> HealthReport:
        if self._database_probe is None:
            return HealthReport(status="ok", version=__version__, database="not_configured")
        if self._database_probe.is_reachable():
            return HealthReport(status="ok", version=__version__, database="ok", repositories=self._repositories())
        return HealthReport(status="degraded", version=__version__, database="unavailable")

    def _repositories(self) -> list[RepositoryActivity]:
        """The last poll and build per repository; empty when unavailable, which never fails the health check."""
        if self._activity is None:
            return []
        try:
            return self._activity.activity()
        except Exception:
            logger.warning("The repository activity could not be read", exc_info=True)
            return []
