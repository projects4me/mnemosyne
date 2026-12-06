"""The fact builder against real temporary git repositories: polling them, building, and reading the store back."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Connection, select

from app.adapters.gaia_gateway import GaiaRepository
from app.adapters.git_subprocess import SubprocessGitGateway
from app.config import Settings
from app.domain.claims import Claim
from app.domain.conventions import Convention
from app.domain.journal import PollReport
from app.factories.builder import build_builder
from app.repositories.chunk_store import ChunkStore
from app.repositories.claim_store import ClaimStore
from app.repositories.fact_store import FactStore
from app.repositories.fact_tables import facts, source_files
from app.repositories.journal_store import JournalStore
from app.security.secret import Secret
from app.services.builder import Builder, BuildOutcome, BuildUnit
from app.services.poller import RepositoryPoller
from tests.git_helpers import Origin

FileRow = tuple[str, str, str, str]
FactRow = tuple[str, str, str, str, str, str, str, int, int]


class OneRepository:
    """The registry and credentials the poller reads: one repository, no secret."""

    def __init__(self, repository_id: str, url: str) -> None:
        self.repository = GaiaRepository(repository_id, "w1", "p1", url, "main")

    def list_repositories(self) -> list[GaiaRepository]:
        return [self.repository]

    def get(self, repository_id: str) -> Secret | None:
        return None


@dataclass(frozen=True)
class Snapshot:
    """Everything a build stores for a repository, without row ids and timestamps."""

    files: list[FileRow]
    facts: list[FactRow]
    conventions: list[Convention]
    claims: list[Claim]


@dataclass
class BuildBench:
    """A repository on `origin`, its mirror, and the stores on one connection."""

    connection: Connection
    origin: Origin
    repository_id: str
    git: SubprocessGitGateway
    builder: Builder

    @classmethod
    def create(
        cls,
        connection: Connection,
        origin: Origin,
        data_dir: Path,
        repository_id: str,
        builder: Callable[[SubprocessGitGateway], Builder] | None = None,
    ) -> "BuildBench":
        git = SubprocessGitGateway(data_dir)
        made = builder(git) if builder is not None else build_builder(Settings(), git)
        return cls(connection, origin, repository_id, git, made)

    @property
    def unit(self) -> BuildUnit:
        return BuildUnit(
            FactStore(self.connection),
            JournalStore(self.connection),
            ClaimStore(self.connection),
            ChunkStore(self.connection),
            self.connection.begin_nested,
        )

    @property
    def journal(self) -> JournalStore:
        return JournalStore(self.connection)

    @property
    def store(self) -> FactStore:
        return FactStore(self.connection)

    def poll(self) -> PollReport:
        source = OneRepository(self.repository_id, self.origin.url)
        return RepositoryPoller(self.git).run(source, source, self.journal)

    def incremental(self) -> BuildOutcome:
        return self.builder.incremental(self.repository_id, self.unit)

    def full(self) -> BuildOutcome:
        return self.builder.full(self.repository_id, self.unit)

    def snapshot(self) -> Snapshot:
        return snapshot(self.connection, self.repository_id)

    def full_rebuild_snapshot(self) -> Snapshot:
        """What a full rebuild at the polled head stores, without keeping it (the savepoint is rolled back)."""
        savepoint = self.connection.begin_nested()
        try:
            outcome = self.full()
            assert outcome.error is None, outcome.error
            return self.snapshot()
        finally:
            savepoint.rollback()


def snapshot(connection: Connection, repository_id: str) -> Snapshot:
    files = connection.execute(
        select(source_files.c.path, source_files.c.commit, source_files.c.content_hash, source_files.c.parser).where(
            source_files.c.repository_id == repository_id
        )
    ).all()
    fact_rows = connection.execute(
        select(
            source_files.c.path,
            source_files.c.commit,
            facts.c.identity,
            facts.c.subject,
            facts.c.predicate,
            facts.c.value,
            facts.c.kind,
            facts.c.line_start,
            facts.c.line_end,
        )
        .join(source_files, source_files.c.id == facts.c.source_file_id)
        .where(source_files.c.repository_id == repository_id)
    ).all()
    return Snapshot(
        files=sorted((row.path, row.commit, row.content_hash, row.parser) for row in files),
        facts=sorted(
            (
                row.path,
                row.commit,
                row.identity,
                row.subject,
                row.predicate,
                json.dumps(row.value, sort_keys=True),
                row.kind,
                row.line_start,
                row.line_end,
            )
            for row in fact_rows
        ),
        conventions=FactStore(connection).conventions_of([repository_id]),
        claims=ClaimStore(connection).repository_claims(repository_id),
    )
