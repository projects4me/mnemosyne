"""Use case: bring the repository registry in line with Gaia (new, changed and deleted repositories)."""

import logging
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Protocol

from app.adapters.gaia_gateway import GaiaGateway, GaiaProject, GaiaRepository
from app.domain.registry import SyncReport

logger = logging.getLogger(__name__)

__all__ = ["RegistrySync", "RegistryWriter", "SyncReport", "utc_now"]


class RegistryWriter(Protocol):
    """Where the mirror is written; RegistryStore is the Postgres implementation."""

    def replace_repositories(self, current: Iterable[GaiaRepository], synced_at: datetime) -> SyncReport: ...

    def replace_projects(self, current: Iterable[GaiaProject], synced_at: datetime) -> None: ...


def utc_now() -> datetime:
    return datetime.now(UTC)


class RegistrySync:
    """Reads every repository and project from Gaia, then replaces the mirror with them.

    Both lists are read before anything is written, so a Gaia failure (any GaiaError, raised as is) leaves the
    mirror unchanged. The caller owns the transaction the writer works in.
    """

    def __init__(self, gateway: GaiaGateway, clock: Callable[[], datetime] = utc_now) -> None:
        self._gateway = gateway
        self._clock = clock

    async def run(self, writer: RegistryWriter) -> SyncReport:
        found_repositories = await self._gateway.list_repositories()
        found_projects = await self._gateway.list_projects()
        synced_at = self._clock()
        writer.replace_projects(found_projects, synced_at)
        report = writer.replace_repositories(found_repositories, synced_at)
        logger.info(
            "Synced the repository registry: %d added, %d changed, %d removed",
            len(report.added),
            len(report.changed),
            len(report.removed),
        )
        return report
