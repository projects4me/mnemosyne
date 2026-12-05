"""The health use case: the running version, whether the database is reachable and whether Mnemosyne has its Gaia
service credential (D-009)."""

import logging
from dataclasses import dataclass, field
from typing import Literal, Protocol

from app import __version__
from app.domain.activity import RepositoryActivity

logger = logging.getLogger(__name__)

DatabaseState = Literal["ok", "unavailable", "not_configured"]
IdentityState = Literal["ready", "pending", "failed", "not_configured"]


class DatabaseProbe(Protocol):
    def is_reachable(self) -> bool: ...


class ActivityReader(Protocol):
    def activity(self) -> list[RepositoryActivity]: ...


class IdentityStatus(Protocol):
    """ServiceIdentity is the implementation."""

    @property
    def state(self) -> IdentityState: ...


@dataclass(frozen=True)
class HealthReport:
    status: Literal["ok", "degraded"]
    version: str
    database: DatabaseState
    repositories: list[RepositoryActivity] = field(default_factory=list)
    gaia_identity: IdentityState = "not_configured"


class HealthCheck:
    def __init__(
        self,
        database_probe: DatabaseProbe | None,
        activity: ActivityReader | None = None,
        identity: IdentityStatus | None = None,
    ) -> None:
        self._database_probe = database_probe
        self._activity = activity
        self._identity = identity

    def report(self) -> HealthReport:
        """Pending enrollment is not degraded (the service answers and waits); an unreadable credential is."""
        identity: IdentityState = self._identity.state if self._identity is not None else "not_configured"
        healthy: Literal["ok", "degraded"] = "degraded" if identity == "failed" else "ok"
        if self._database_probe is None:
            return HealthReport(healthy, __version__, "not_configured", gaia_identity=identity)
        if self._database_probe.is_reachable():
            return HealthReport(healthy, __version__, "ok", self._repositories(), identity)
        return HealthReport("degraded", __version__, "unavailable", gaia_identity=identity)

    def _repositories(self) -> list[RepositoryActivity]:
        """The last poll and build per repository; empty when unavailable, which never fails the health check."""
        if self._activity is None:
            return []
        try:
            return self._activity.activity()
        except Exception:
            logger.warning("The repository activity could not be read", exc_info=True)
            return []
