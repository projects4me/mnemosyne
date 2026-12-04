"""The health use case: the running version and whether the database is reachable."""

from dataclasses import dataclass
from typing import Literal, Protocol

from app import __version__

DatabaseState = Literal["ok", "unavailable", "not_configured"]


class DatabaseProbe(Protocol):
    def is_reachable(self) -> bool: ...


@dataclass(frozen=True)
class HealthReport:
    status: Literal["ok", "degraded"]
    version: str
    database: DatabaseState


class HealthCheck:
    def __init__(self, database_probe: DatabaseProbe | None) -> None:
        self._database_probe = database_probe

    def report(self) -> HealthReport:
        if self._database_probe is None:
            return HealthReport(status="ok", version=__version__, database="not_configured")
        if self._database_probe.is_reachable():
            return HealthReport(status="ok", version=__version__, database="ok")
        return HealthReport(status="degraded", version=__version__, database="unavailable")
