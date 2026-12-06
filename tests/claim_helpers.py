"""The Gaia claim build against real Postgres and a fake Gaia: syncing the sources, building the claims, indexing
model facts for subjects to resolve against, and reading the claims back."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Connection

from app.config import Settings
from app.domain.claims import Claim
from app.domain.sources import SourceSyncReport
from app.factories.claims import build_claim_builder
from app.parsers.base import SourceFile
from app.parsers.gaia_metadata import GaiaModelMetadataParser
from app.repositories.chunk_store import ChunkStore
from app.repositories.claim_store import ClaimStore
from app.repositories.fact_store import FactStore
from app.repositories.fact_store import SourceFile as IndexedFile
from app.repositories.source_store import SourceStore
from app.services.claim_build import ClaimBuildOutcome, ClaimBuildUnit, GaiaClaimBuilder
from app.services.source_sync import SourceSync, SourceWriter
from tests.gaia_source_fakes import FakeGaia

MODEL_REPOSITORY = "repo-models"


@dataclass
class ClaimBench:
    """A fake Gaia, the source copy and the claim store on one connection."""

    connection: Connection
    gaia: FakeGaia
    builder: GaiaClaimBuilder

    @classmethod
    def create(cls, connection: Connection, builder: GaiaClaimBuilder | None = None) -> "ClaimBench":
        return cls(connection, FakeGaia(), builder or build_claim_builder(Settings(_env_file=None)))

    @property
    def unit(self) -> ClaimBuildUnit:
        connection = self.connection
        return ClaimBuildUnit(
            ClaimStore(connection),
            SourceStore(connection),
            FactStore(connection),
            ChunkStore(connection),
            connection.begin_nested,
        )

    @property
    def claims(self) -> ClaimStore:
        return ClaimStore(self.connection)

    @property
    def chunks(self) -> ChunkStore:
        return ChunkStore(self.connection)

    @property
    def sources(self) -> SourceStore:
        return SourceStore(self.connection)

    @contextmanager
    def _begin(self) -> Iterator[SourceWriter]:
        with self.connection.begin_nested():
            yield SourceStore(self.connection)

    async def sync(self) -> SourceSyncReport:
        return await SourceSync(self.gaia, overlap_seconds=0).run(self._begin)

    def incremental(self) -> ClaimBuildOutcome:
        return self.builder.incremental(self.unit)

    def full(self) -> ClaimBuildOutcome:
        return self.builder.full(self.unit)

    def snapshot(self) -> list[Claim]:
        return self.claims.gaia_claims()

    def full_rebuild_snapshot(self) -> list[Claim]:
        """What a full claim build stores, without keeping it (the savepoint is rolled back)."""
        savepoint = self.connection.begin_nested()
        try:
            outcome = self.full()
            assert outcome.error is None, outcome.error
            return self.snapshot()
        finally:
            savepoint.rollback()

    def index_models(self, paths: list[Path], repository_id: str = MODEL_REPOSITORY) -> None:
        """Stores the facts of Gaia model metadata files, as a repository build would."""
        parser = GaiaModelMetadataParser()
        store = FactStore(self.connection)
        for path in paths:
            relative = f"app/metadata/model/{path.name}"
            result = parser.parse(SourceFile(repository_id, "c1", relative, path.read_text(encoding="utf-8")))
            store.replace_file_facts(IndexedFile(repository_id, relative, "c1", "h", parser.name), result.facts)
