"""The scheduled jobs: sync the registry, poll, and build, each in its own transaction.

A build takes the repository's advisory lock first and skips the repository when another instance holds it, then
re-checks that the build is still needed, so two instances never build one repository twice. The Gaia claims are
built incrementally after each successful Gaia source sync and in full after the nightly fact builds (so claims
re-resolve against models indexed since they were read), under their own advisory lock.
"""

import asyncio
import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from typing import Protocol

from app.domain.activity import RepositoryActivity
from app.services.builder import (
    Builder,
    BuildJournal,
    BuildStatus,
    BuildUnit,
    FactWriter,
    RepositoryChunkWriter,
    RepositoryClaimWriter,
)
from app.services.chunk_embedding import ChunkEmbedding, EmbeddingStore
from app.services.claim_build import (
    ClaimBuildUnit,
    GaiaChunkWriter,
    GaiaClaimBuilder,
    GaiaClaimWriter,
    SourceCopy,
)
from app.services.poller import CredentialSource, Journal, RepositoryPoller, RepositorySource
from app.services.registry_sync import RegistrySync, RegistryWriter
from app.services.source_sync import SourceSync, SourceWriter

logger = logging.getLogger(__name__)

# The advisory lock key of the Gaia claim build, beside the repository ids.
CLAIMS_LOCK = "gaia-claims"
# ... and of the chunk embedding step.
EMBEDDING_LOCK = "chunk-embeddings"


class RegistryMirror(RegistryWriter, RepositorySource, Protocol):
    """The registry store: written by the sync, read by the poller."""


class WorkJournal(Journal, BuildJournal, Protocol):
    """The journal store: written by the poller, read and marked by the builder."""


class SourceMirror(SourceWriter, SourceCopy, Protocol):
    """The source store: written by the source sync, read and marked by the claim build."""


class ClaimKeeper(RepositoryClaimWriter, GaiaClaimWriter, Protocol):
    """The claim store: decision-record claims written by the fact build, Gaia claims by the claim build."""


class ChunkKeeper(RepositoryChunkWriter, GaiaChunkWriter, EmbeddingStore, Protocol):
    """The chunk store: decision-record chunks written by the fact build, Gaia chunks by the claim build, and the
    embeddings by the embedding step."""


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

    @property
    def sources(self) -> SourceMirror: ...

    @property
    def claims(self) -> ClaimKeeper: ...

    @property
    def chunks(self) -> ChunkKeeper: ...

    def savepoint(self) -> AbstractContextManager[object]: ...

    def try_lock(self, repository_id: str) -> bool: ...


class UnitOfWork(Protocol):
    def begin(self) -> AbstractContextManager[Work]: ...


Needed = Callable[[RepositoryActivity], bool]


class Maintenance:
    """Implements the scheduler's jobs on a unit of work."""

    def __init__(
        self,
        uow: UnitOfWork,
        sync: RegistrySync,
        poller: RepositoryPoller,
        builder: Builder,
        sources: SourceSync | None = None,
        claims: GaiaClaimBuilder | None = None,
        embedding: ChunkEmbedding | None = None,
    ) -> None:
        self._uow = uow
        self._sync = sync
        self._poller = poller
        self._builder = builder
        self._sources = sources
        self._claims = claims
        self._embedding = embedding

    async def sync_registry(self) -> None:
        with self._uow.begin() as work:
            await self._sync.run(work.registry)

    async def poll(self) -> None:
        """Polls the repositories, then the Gaia sources, then builds the claims of the sources that changed; a
        failure of the repository poll does not skip the others."""
        poll_error: Exception | None = None
        try:
            await asyncio.to_thread(self._poll)
        except Exception as error:
            poll_error = error
        if self._sources is not None:
            try:
                await self._sources.run(self._begin_sources)
            except Exception:
                if poll_error is None:
                    raise
                logger.exception("The Gaia source sync failed after the repository poll failed")
            else:
                await asyncio.to_thread(self._build_claims, full=False)
        await asyncio.to_thread(self._embed)
        if poll_error is not None:
            raise poll_error

    async def build_requested(self) -> None:
        await self._build_all(lambda activity: activity.full_build_requested)
        await asyncio.to_thread(self._embed)

    async def build_nightly(self, slot: datetime) -> None:
        await self._build_all(
            lambda activity: activity.last_build_at is None
            or activity.last_build_at < slot
            or activity.last_build_status == "failed"
        )
        await asyncio.to_thread(self._build_claims, full=True)
        await asyncio.to_thread(self._embed)

    async def _build_all(self, needed: Needed) -> None:
        for repository_id in await asyncio.to_thread(self._ids, needed):
            await asyncio.to_thread(self._build, repository_id, needed)

    @contextmanager
    def _begin_sources(self) -> Iterator[SourceWriter]:
        with self._uow.begin() as work:
            yield work.sources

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
                unit = BuildUnit(work.facts, work.journal, work.claims, work.chunks, work.savepoint)
                outcome = self._builder.incremental(repository_id, unit)
                if outcome.status is BuildStatus.FAILED:
                    logger.warning("Scheduled build of repository %s failed: %s", repository_id, outcome.error)
        except Exception:
            logger.exception("Scheduled build of repository %s failed", repository_id)

    def _build_claims(self, full: bool) -> None:
        """Builds the Gaia claims if nobody else is; a failure is logged, the previous claims stay."""
        if self._claims is None:
            return
        try:
            with self._uow.begin() as work:
                if not work.try_lock(CLAIMS_LOCK):
                    logger.info("The Gaia claims are being built elsewhere; skipped")
                    return
                unit = ClaimBuildUnit(work.claims, work.sources, work.facts, work.chunks, work.savepoint)
                outcome = self._claims.full(unit) if full else self._claims.incremental(unit)
                if outcome.status is BuildStatus.FAILED:
                    logger.warning("Scheduled claim build failed: %s", outcome.error)
        except Exception:
            logger.exception("Scheduled claim build failed")

    def _embed(self) -> None:
        """Embeds the chunks that have no embedding if nobody else is; a failure is logged, keyword search stays."""
        if self._embedding is None:
            return
        try:
            # One short transaction (and lock) per batch, so progress is kept and no row lock outlives a batch.
            while True:
                with self._uow.begin() as work:
                    if not work.try_lock(EMBEDDING_LOCK):
                        logger.info("The chunks are being embedded elsewhere; skipped")
                        return
                    if not self._embedding.run(work.chunks, max_batches=1):
                        return
        except Exception:
            logger.exception("Scheduled chunk embedding failed")
