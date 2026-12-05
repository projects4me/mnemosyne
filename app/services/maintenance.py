"""The scheduled jobs: sync the registry, poll, and build, each in its own transaction.

A build takes the repository's advisory lock first and skips the repository when another instance holds it, then
re-checks that the build is still needed, so two instances never build one repository twice.
"""

import asyncio
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Protocol

from app.domain.activity import RepositoryActivity
from app.services.builder import Builder, BuildJournal, BuildStatus, BuildUnit, FactWriter
from app.services.poller import CredentialSource, Journal, RepositoryPoller, RepositorySource
from app.services.registry_sync import RegistrySync, RegistryWriter

logger = logging.getLogger(__name__)


class RegistryMirror(RegistryWriter, RepositorySource, Protocol):
    """The registry store: written by the sync, read by the poller."""


class WorkJournal(Journal, BuildJournal, Protocol):
    """The journal store: written by the poller, read and marked by the builder."""


class ActivitySource(Protocol):
    def activity(self) -> list[RepositoryActivity]: ...


class Work(Protocol):
    """One transaction with its stores; SqlWork is the Postgres implementation."""

    @property
    def registry(self) -> RegistryMirror: ...

    @property
    def credentials(self) -> CredentialSource: ...

    @property
    def journal(self) -> WorkJournal: ...

    @property
    def facts(self) -> FactWriter: ...

    @property
    def activity_source(self) -> ActivitySource: ...

    def savepoint(self) -> AbstractContextManager[object]: ...

    def try_lock(self, repository_id: str) -> bool: ...


class UnitOfWork(Protocol):
    def begin(self) -> AbstractContextManager[Work]: ...


Needed = Callable[[RepositoryActivity], bool]


class Maintenance:
    """Implements the scheduler's jobs on a unit of work."""

    def __init__(self, uow: UnitOfWork, sync: RegistrySync, poller: RepositoryPoller, builder: Builder) -> None:
        self._uow = uow
        self._sync = sync
        self._poller = poller
        self._builder = builder

    async def sync_registry(self) -> None:
        with self._uow.begin() as work:
            await self._sync.run(work.registry)

    async def poll(self) -> None:
        await asyncio.to_thread(self._poll)

    async def build_requested(self) -> None:
        await self._build_all(lambda activity: activity.full_build_requested)

    async def build_nightly(self, slot: datetime) -> None:
        await self._build_all(
            lambda activity: activity.last_build_at is None
            or activity.last_build_at < slot
            or activity.last_build_status == "failed"
        )

    async def _build_all(self, needed: Needed) -> None:
        for repository_id in await asyncio.to_thread(self._ids, needed):
            await asyncio.to_thread(self._build, repository_id, needed)

    def _poll(self) -> None:
        with self._uow.begin() as work:
            self._poller.run(work.registry, work.credentials, work.journal)

    def _ids(self, needed: Needed) -> list[str]:
        with self._uow.begin() as work:
            return [item.repository_id for item in work.activity_source.activity() if needed(item)]

    def _build(self, repository_id: str, needed: Needed) -> None:
        """Builds one repository if nobody else is and it still needs it; one failure leaves the others to run."""
        try:
            with self._uow.begin() as work:
                if not work.try_lock(repository_id):
                    logger.info("Repository %s is being built elsewhere; skipped", repository_id)
                    return
                current = [a for a in work.activity_source.activity() if a.repository_id == repository_id]
                if not current or not needed(current[0]):
                    return
                unit = BuildUnit(work.facts, work.journal, work.savepoint)
                outcome = self._builder.incremental(repository_id, unit)
                if outcome.status is BuildStatus.FAILED:
                    logger.warning("Scheduled build of repository %s failed: %s", repository_id, outcome.error)
        except Exception:
            logger.exception("Scheduled build of repository %s failed", repository_id)
