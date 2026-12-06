"""Use case: keep the claims and the search chunks of the Gaia sources in step with the source copy, in full or from
the source journal (D-010, D-012).

A full build drops every Gaia claim and extracts the claims of every live source in the copy. An incremental build
reads the source journal entries no build consumed yet and, for each source they name, replaces its claims with the
ones extracted from its current row; a deleted source, or one of a purged project, is no longer live, so its claims
are only dropped. Both mark the entries consumed and record the build in one savepoint, so the invariant of D-006
extends to claims: after any sequence of source changes an incremental build gives exactly the claims of a full
rebuild. A build that fails rolls back to the previous claims and is recorded as failed.

The same pass cuts each source's text into chunks for search; the chunks follow the sources exactly as the claims do
(a full build keeps the chunks of unchanged text, so their embeddings are not lost, and drops those of sources that
are gone). Embedding them is a separate step (ChunkEmbedding) that cannot fail this build.

Subjects resolve against the models of the repository facts current at build time (every repository's). Each build
records that model set; when it has changed since the last successful build (a model was indexed or removed), an
incremental build runs as a full one, so every claim is re-read against the current models.
"""

import logging
from collections.abc import Callable, Collection, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from app.claims.extractor import ClaimExtractor, ClaimSource, ExtractorFor
from app.claims.gaia_sources import claim_sources
from app.domain.chunks import Chunk
from app.domain.claims import Claim
from app.domain.sources import RecordKey, SourceJournalEntry, SourceRecord
from app.repositories.fact_store import BuildKind
from app.services.builder import ERROR_LIMIT, BuildStatus

logger = logging.getLogger(__name__)


class GaiaClaimWriter(Protocol):
    """Where the Gaia claims and their builds are kept; ClaimStore is the Postgres implementation."""

    def replace_record_claims(self, record: RecordKey, record_claims: Sequence[Claim]) -> None: ...

    def delete_gaia_claims(self) -> int: ...

    def start_build(self, kind: BuildKind, models: Collection[str] = ()) -> int: ...

    def finish_build(self, build_id: int, error: str | None = None) -> None: ...

    def last_built_models(self) -> frozenset[str] | None: ...


class GaiaChunkWriter(Protocol):
    """Where the chunks of the Gaia sources are kept; ChunkStore is the Postgres implementation."""

    def replace_record_chunks(self, record: RecordKey, record_chunks: Sequence[Chunk]) -> None: ...

    def gaia_record_keys(self) -> set[RecordKey]: ...


Chunking = Callable[[ClaimSource], list[Chunk]]


class SourceCopy(Protocol):
    """The source copy and its journal as a claim build reads them; SourceStore is the Postgres implementation."""

    def live_record(self, source_type: str, gaia_id: str) -> SourceRecord | None: ...

    def live_records(self) -> list[SourceRecord]: ...

    def pending_changes(self) -> list[SourceJournalEntry]: ...

    def mark_consumed(self, entry_ids: Sequence[int], build_id: int) -> None: ...


class ModelIndex(Protocol):
    """The models the repository facts are about; FactStore is the Postgres implementation."""

    def model_names(self, repository_ids: Collection[str] | None = None) -> frozenset[str]: ...


@dataclass(frozen=True)
class ClaimBuildUnit:
    """The stores a claim build works on, on one connection the caller owns the transaction of, and how to open a
    savepoint on it: a failed build rolls back to it."""

    claims: GaiaClaimWriter
    sources: SourceCopy
    models: ModelIndex
    chunks: GaiaChunkWriter
    savepoint: Callable[[], AbstractContextManager[object]]


@dataclass(frozen=True)
class ClaimBuildOutcome:
    status: BuildStatus  # succeeded, failed or up_to_date
    kind: BuildKind
    build_id: int | None = None
    sources: int = 0  # how many source rows were read
    diagnostics: int = 0
    error: str | None = None


class GaiaClaimBuilder:
    """Runs full and incremental Gaia claim builds; the caller commits the transaction the unit's stores work in."""

    def __init__(self, extractor_for: ExtractorFor, chunking: Chunking) -> None:
        self._extractor_for = extractor_for
        self._chunking = chunking

    def full(self, unit: ClaimBuildUnit) -> ClaimBuildOutcome:
        """Rebuilds every Gaia claim from the live sources of the copy."""
        return self._run(BuildKind.FULL, unit, unit.models.model_names())

    def incremental(self, unit: ClaimBuildUnit) -> ClaimBuildOutcome:
        """Applies the pending source journal entries; a full build when no claim build has succeeded yet or the
        models changed since the last one that did."""
        models = unit.models.model_names()
        if unit.claims.last_built_models() != models:
            return self._run(BuildKind.FULL, unit, models)
        if not unit.sources.pending_changes():
            return ClaimBuildOutcome(BuildStatus.UP_TO_DATE, BuildKind.INCREMENTAL)
        return self._run(BuildKind.INCREMENTAL, unit, models)

    def _run(self, kind: BuildKind, unit: ClaimBuildUnit, models: frozenset[str]) -> ClaimBuildOutcome:
        build_id = unit.claims.start_build(kind, models)
        try:
            with unit.savepoint():
                pending = unit.sources.pending_changes()
                extractor = self._extractor_for(models)
                if kind is BuildKind.FULL:
                    unit.claims.delete_gaia_claims()
                    records = unit.sources.live_records()
                    read: list[tuple[RecordKey, SourceRecord | None]] = [
                        (RecordKey(record.type, record.gaia_id), record) for record in records
                    ]
                else:
                    keys = sorted({RecordKey(entry.type, entry.gaia_id) for entry in pending})
                    read = [(key, unit.sources.live_record(key.type, key.gaia_id)) for key in keys]
                diagnostics = sum(self._replace(unit, extractor, key, record) for key, record in read)
                if kind is BuildKind.FULL:  # chunks are kept, not dropped first, so unchanged text keeps its embedding
                    for gone in sorted(unit.chunks.gaia_record_keys() - {key for key, _ in read}):
                        unit.chunks.replace_record_chunks(gone, [])
                unit.sources.mark_consumed([entry.id for entry in pending], build_id)
                unit.claims.finish_build(build_id)
        except Exception as error:  # any failure, an extractor's bug included, rolls the build back
            message = f"{type(error).__name__}: {error}"[:ERROR_LIMIT]
            logger.exception("Claim build %d failed", build_id)
            unit.claims.finish_build(build_id, error=message)
            return ClaimBuildOutcome(BuildStatus.FAILED, kind, build_id, error=message)
        logger.info(
            "Built the Gaia claims (%s): %d source(s) read, %d diagnostic(s)", kind.value, len(read), diagnostics
        )
        return ClaimBuildOutcome(BuildStatus.SUCCEEDED, kind, build_id, len(read), diagnostics)

    def _replace(
        self, unit: ClaimBuildUnit, extractor: ClaimExtractor, key: RecordKey, record: SourceRecord | None
    ) -> int:
        """Replaces the claims and the chunks of one source row with those of its current text (none when it is
        gone); returns how many diagnostics the extraction gave."""
        found: list[Claim] = []
        pieces: list[Chunk] = []
        diagnostics = 0
        for source in claim_sources(record) if record is not None else []:
            extraction = extractor.extract(source)
            found.extend(extraction.claims)
            diagnostics += len(extraction.diagnostics)
            pieces.extend(self._chunking(source))
        unit.claims.replace_record_claims(key, found)
        unit.chunks.replace_record_chunks(key, pieces)
        return diagnostics
