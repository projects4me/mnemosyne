"""Use case: turn a repository's files into facts and conventions, in full or from the change journal (D-006).

A full build parses every file a parser reads at the head the last poll saw. An incremental build reads the
journal entries no build consumed yet, re-parses the added, modified and renamed files at that head, drops the facts
of deleted and renamed-away files, and moves the untouched files to the head (they are byte-equal there). Both
re-mine the conventions from the model files at the head, mark the entries consumed and record the build in one
savepoint, so the invariant holds: after any sequence of changes an incremental build gives exactly the facts of a
full rebuild. A parser diagnostic is stored with the build, never fatal. A build that fails rolls back to the
previous facts and is recorded as failed (`build_failed`, D-007).

Every build, full or incremental, also re-reads the claims and the search chunks of every decision record file at
the head (D-012), with subjects resolved against the repository's models after the build: decision files are few and
small, and reading them all keeps their claims equal to a full rebuild's even when only a model file changed.
"""

import hashlib
import logging
from collections.abc import Callable, Collection, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from app.adapters.git_gateway import GitGateway
from app.chunks.chunker import Chunker
from app.claims.extractor import ClaimExtractor, ClaimSource, ExtractorFor
from app.conventions.mining import ConventionMining
from app.domain.chunks import Chunk
from app.domain.claims import Claim, SourceType
from app.domain.conventions import Convention
from app.domain.facts import Fact
from app.domain.journal import RecordedHead
from app.parsers.base import Diagnostic, Parser
from app.parsers.base import SourceFile as ParserInput
from app.parsers.registry import ParserRegistry, RepositoryParsers
from app.repositories.fact_store import Build, BuildKind
from app.repositories.fact_store import SourceFile as IndexedFile
from app.repositories.journal_store import JournalEntry

logger = logging.getLogger(__name__)

ERROR_LIMIT = 500


class FactWriter(Protocol):
    """Where facts, conventions and builds are kept; FactStore is the Postgres implementation."""

    def replace_file_facts(self, source: IndexedFile, file_facts: Sequence[Fact]) -> None: ...

    def delete_file(self, repository_id: str, path: str) -> bool: ...

    def delete_repository_files(self, repository_id: str) -> int: ...

    def advance_commit(self, repository_id: str, commit: str) -> None: ...

    def replace_conventions(self, repository_id: str, repository_conventions: Sequence[Convention]) -> None: ...

    def start_build(self, repository_id: str, kind: BuildKind, from_commit: str | None, to_commit: str) -> int: ...

    def finish_build(self, build_id: int, error: str | None = None) -> None: ...

    def record_diagnostics(self, build_id: int, diagnostics: Sequence[Diagnostic]) -> None: ...

    def latest_successful_builds(self, repository_ids: Collection[str]) -> dict[str, Build]: ...

    def model_names(self, repository_ids: Collection[str] | None = None) -> frozenset[str]: ...


class RepositoryClaimWriter(Protocol):
    """Where a repository's decision-record claims are kept; ClaimStore is the Postgres implementation."""

    def replace_repository_claims(self, repository_id: str, repository_claims: Sequence[Claim]) -> None: ...


class RepositoryChunkWriter(Protocol):
    """Where a repository's decision-record chunks are kept; ChunkStore is the Postgres implementation."""

    def replace_repository_chunks(self, repository_id: str, repository_chunks: Sequence[Chunk]) -> None: ...


class BuildJournal(Protocol):
    """The change journal the poller wrote; JournalStore is the Postgres implementation."""

    def head_of(self, repository_id: str) -> RecordedHead | None: ...

    def entries(self, repository_id: str, pending_only: bool = True) -> list[JournalEntry]: ...

    def mark_consumed(self, entry_ids: Sequence[int], build_id: int) -> None: ...

    def clear_full_build_request(self, repository_id: str) -> None: ...


@dataclass(frozen=True)
class BuildUnit:
    """The stores a build writes, on one connection the caller owns the transaction of, and how to open a
    savepoint on it (`connection.begin_nested`): a failed build rolls back to it."""

    facts: FactWriter
    journal: BuildJournal
    claims: RepositoryClaimWriter
    chunks: RepositoryChunkWriter
    savepoint: Callable[[], AbstractContextManager[object]]


class BuildStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"  # rolled back, recorded as failed; the previous facts stay
    UP_TO_DATE = "up_to_date"  # nothing journaled since the last build at the polled head: no build recorded
    NOT_POLLED = "not_polled"  # no poll has seen the repository yet: nothing to build from


@dataclass(frozen=True)
class BuildOutcome:
    repository_id: str
    status: BuildStatus
    kind: BuildKind | None = None
    build_id: int | None = None
    commit: str | None = None
    diagnostics: int = 0
    error: str | None = None


class Builder:
    """Runs full and incremental builds; the caller commits the transaction the unit's stores work in."""

    def __init__(
        self,
        git: GitGateway,
        parsers: ParserRegistry,
        conventions: ConventionMining,
        extractor_for: ExtractorFor,
        chunker: Chunker,
    ) -> None:
        self._git = git
        self._parsers = parsers
        self._conventions = conventions
        self._extractor_for = extractor_for
        self._chunker = chunker

    def full(self, repository_id: str, unit: BuildUnit) -> BuildOutcome:
        """Rebuilds the repository's facts and conventions from every file at the polled head."""
        head = unit.journal.head_of(repository_id)
        if head is None:
            return BuildOutcome(repository_id, BuildStatus.NOT_POLLED)
        last = unit.facts.latest_successful_builds([repository_id]).get(repository_id)
        return self._run(_Build(repository_id, BuildKind.FULL, last, head.head_commit), unit)

    def incremental(self, repository_id: str, unit: BuildUnit) -> BuildOutcome:
        """Applies the pending journal entries; falls back to a full build when there is no successful build to
        start from or the poller asked for one (first sight, rewritten history)."""
        head = unit.journal.head_of(repository_id)
        if head is None:
            return BuildOutcome(repository_id, BuildStatus.NOT_POLLED)
        last = unit.facts.latest_successful_builds([repository_id]).get(repository_id)
        if last is None or head.full_build_requested:
            return self._run(_Build(repository_id, BuildKind.FULL, last, head.head_commit), unit)
        build = _Build(repository_id, BuildKind.INCREMENTAL, last, head.head_commit)
        if last.to_commit == head.head_commit and not unit.journal.entries(repository_id):
            return BuildOutcome(repository_id, BuildStatus.UP_TO_DATE, build.kind, commit=head.head_commit)
        return self._run(build, unit)

    def _run(self, build: "_Build", unit: BuildUnit) -> BuildOutcome:
        build_id = unit.facts.start_build(build.repository_id, build.kind, build.from_commit, build.head)
        try:
            with unit.savepoint():
                pending = unit.journal.entries(build.repository_id)
                diagnostics = self._index(build, pending, unit)
                unit.facts.record_diagnostics(build_id, diagnostics)
                unit.journal.mark_consumed([entry.id for entry in pending], build_id)
                if build.kind is BuildKind.FULL:
                    unit.journal.clear_full_build_request(build.repository_id)
                unit.facts.finish_build(build_id)
        except Exception as error:  # any failure, a parser's bug included, rolls the build back
            message = f"{type(error).__name__}: {error}"[:ERROR_LIMIT]
            logger.exception("Build %d of repository %s failed", build_id, build.repository_id)
            unit.facts.finish_build(build_id, error=message)
            return BuildOutcome(
                build.repository_id, BuildStatus.FAILED, build.kind, build_id, build.head, error=message
            )
        logger.info(
            "Built repository %s (%s) at %s: %d diagnostic(s)",
            build.repository_id,
            build.kind.value,
            build.head,
            len(diagnostics),
        )
        return BuildOutcome(
            build.repository_id, BuildStatus.SUCCEEDED, build.kind, build_id, build.head, len(diagnostics)
        )

    def _index(self, build: "_Build", pending: Sequence[JournalEntry], unit: BuildUnit) -> list[Diagnostic]:
        """Re-parses the planned files, drops the facts of the files no parser reads any more, re-mines the
        conventions and re-reads the decision-record claims; returns the parsers' diagnostics."""
        repository_id, head = build.repository_id, build.head
        parsers = self._parsers.for_repository(repository_id)
        present = self._git.list_files(repository_id, head)
        plan = _plan(build.kind, pending, present, parsers)
        if build.kind is BuildKind.FULL:
            unit.facts.delete_repository_files(repository_id)
        for path in plan.to_drop:
            unit.facts.delete_file(repository_id, path)
        if build.kind is BuildKind.INCREMENTAL:
            unit.facts.advance_commit(repository_id, head)
        decision_paths = sorted(path for path in present if parsers.is_decision_file(path))
        contents = self._git.read_files(
            repository_id, head, sorted({*plan.to_parse, *plan.model_paths, *decision_paths})
        )
        diagnostics = [
            item
            for path, parser in plan.to_parse.items()
            for item in _parse(unit.facts, parser, _File(repository_id, head, path), contents[path])
        ]
        model_texts = {path: _text(contents[path]) for path in plan.model_paths}
        unit.facts.replace_conventions(repository_id, self._conventions.mine(repository_id, head, model_texts))
        extractor = self._extractor_for(unit.facts.model_names([repository_id]))
        decision_claims = [
            claim for path in decision_paths for claim in _decision_claims(extractor, path, _text(contents[path]))
        ]
        unit.claims.replace_repository_claims(repository_id, decision_claims)
        unit.chunks.replace_repository_chunks(
            repository_id,
            [
                chunk
                for path in decision_paths
                for chunk in self._chunker.chunks(
                    ClaimSource(SourceType.DECISION, "body", _text(contents[path]), path=path)
                )
            ],
        )
        return diagnostics


@dataclass(frozen=True)
class _Plan:
    """Which files a build parses (with the parser that reads each), which it drops, and the model files the
    convention miners read."""

    to_parse: dict[str, Parser]
    to_drop: list[str]
    model_paths: list[str]


def _plan(
    kind: BuildKind, pending: Sequence[JournalEntry], present: Collection[str], parsers: RepositoryParsers
) -> _Plan:
    readers = {path: parser for path in present if (parser := parsers.parser_for(path)) is not None}
    model_paths = [path for path in present if parsers.is_model_file(path)]
    if kind is BuildKind.FULL:
        return _Plan({path: readers[path] for path in sorted(readers)}, [], model_paths)
    touched = _touched_paths(pending)
    to_parse = {path: readers[path] for path in sorted(touched & readers.keys())}
    return _Plan(to_parse, sorted(touched - readers.keys()), model_paths)


def _parse(facts: FactWriter, parser: Parser, file: "_File", content: bytes) -> tuple[Diagnostic, ...]:
    """Parses one file and replaces its facts; the file row is written even without facts (it was read)."""
    result = parser.parse(ParserInput(file.repository_id, file.commit, file.path, _text(content)))
    indexed = IndexedFile(file.repository_id, file.path, file.commit, hashlib.sha256(content).hexdigest(), parser.name)
    facts.replace_file_facts(indexed, result.facts)
    return result.diagnostics


def _decision_claims(extractor: ClaimExtractor, path: str, text: str) -> tuple[Claim, ...]:
    """The claims of one decision record file, read as one text (field `body`). The extractor's diagnostics are not
    kept: every record's Status/Decision table under a heading naming a model has no Field column, by design."""
    return extractor.extract(ClaimSource(SourceType.DECISION, "body", text, path=path)).claims


@dataclass(frozen=True)
class _File:
    repository_id: str
    commit: str
    path: str


@dataclass(frozen=True)
class _Build:
    repository_id: str
    kind: BuildKind
    last: Build | None
    head: str

    @property
    def from_commit(self) -> str | None:
        return None if self.last is None else self.last.to_commit


def _touched_paths(entries: Sequence[JournalEntry]) -> set[str]:
    """Every path an entry changed, a rename's old path included: each is re-parsed or dropped at the head."""
    paths = {entry.change.path for entry in entries}
    paths.update(entry.change.old_path for entry in entries if entry.change.old_path is not None)
    return paths


def _text(content: bytes) -> str:
    # A file that is not UTF-8 gets U+FFFD for its bad bytes; the parsers report what they then cannot read.
    return content.decode("utf-8", errors="replace")
