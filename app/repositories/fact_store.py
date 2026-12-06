"""The fact store: facts per source file, conventions per repository and the build log, in Postgres.

Facts are stored one row per piece of evidence, under the source file that holds it, so a build replaces exactly
the facts of the files that changed. The store works on a connection the caller opened and owns the transaction of.
"""

import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Connection, Row, bindparam, delete, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.domain.conventions import Convention, ConventionException
from app.domain.facts import Evidence, Fact, Kind
from app.parsers.base import Diagnostic
from app.repositories.credential_store import require_repository_id
from app.repositories.fact_tables import build_diagnostics, builds, conventions, facts, source_files
from app.serialisation.contract_json import (
    SerialisationError,
    evidence_from_json,
    evidence_to_json,
    exception_from_json,
    exception_to_json,
)

logger = logging.getLogger(__name__)

CONVENTION_PREFIX = f"{Kind.CONVENTION.value}:"
MODEL_PREFIX = f"{Kind.MODEL.value}:"


class BuildKind(StrEnum):
    FULL = "full"
    INCREMENTAL = "incremental"


class BuildStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True)
class SourceFile:
    """A file the facts were read from: the commit and content hash say which version, the parser which reader."""

    repository_id: str
    path: str
    commit: str
    content_hash: str
    parser: str


@dataclass(frozen=True)
class Build:
    id: int
    repository_id: str
    kind: BuildKind
    from_commit: str | None
    to_commit: str
    status: BuildStatus
    started_at: datetime
    finished_at: datetime | None
    error: str | None


class FactStore:
    """Replaces and queries facts, conventions and builds; every query is limited to the repository ids passed in."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def replace_file_facts(self, source: SourceFile, file_facts: Sequence[Fact]) -> None:
        """Atomically swaps the facts of one file for `file_facts`; on any failure the old facts stay.

        Each fact must have evidence in this file; the rows keep that evidence's lines. Two concurrent replaces
        of the same file run one after the other (the file's row is locked), so the last one wins whole.
        """
        require_repository_id(source.repository_id)
        placed = [(fact, _evidence_in(source, fact)) for fact in file_facts]
        with self._connection.begin_nested():
            file_id = self._lock_file(source)
            self._connection.execute(delete(facts).where(facts.c.source_file_id == file_id))
            rows = [
                {
                    "identity": fact.identity,
                    "subject": fact.subject,
                    "predicate": fact.predicate,
                    "value": fact.value,
                    "kind": fact.kind.value,
                    "source_file_id": file_id,
                    "line_start": item.line_start,
                    "line_end": item.line_end,
                }
                for fact, evidence in placed
                for item in evidence
            ]
            if rows:
                self._connection.execute(pg_insert(facts).values(rows).on_conflict_do_nothing())
        logger.info("Replaced the facts of %s in repository %s: %d rows", source.path, source.repository_id, len(rows))

    def delete_file(self, repository_id: str, path: str) -> bool:
        """Removes a file and its facts (cascade); False when it was not indexed."""
        require_repository_id(repository_id)
        result = self._connection.execute(
            delete(source_files).where(source_files.c.repository_id == repository_id, source_files.c.path == path)
        )
        return result.rowcount > 0

    def delete_repository_files(self, repository_id: str) -> int:
        """Removes every file of the repository and their facts (a full rebuild starts from nothing); returns how
        many files were removed."""
        require_repository_id(repository_id)
        result = self._connection.execute(delete(source_files).where(source_files.c.repository_id == repository_id))
        return result.rowcount

    def advance_commit(self, repository_id: str, commit: str) -> None:
        """Points every indexed file of the repository at `commit`.

        For the files an incremental build did not touch: they are byte-equal at `commit`, so their facts and
        evidence lines hold there too, and the store reads as a full rebuild at `commit` would.
        """
        require_repository_id(repository_id)
        self._connection.execute(
            update(source_files)
            .where(source_files.c.repository_id == repository_id, source_files.c.commit != commit)
            .values(commit=commit)
        )

    def file_hashes(self, repository_id: str) -> dict[str, str]:
        """Path to content hash of every indexed file of the repository, for deciding what changed."""
        require_repository_id(repository_id)
        rows = self._connection.execute(
            select(source_files.c.path, source_files.c.content_hash).where(
                source_files.c.repository_id == repository_id
            )
        )
        return {row.path: row.content_hash for row in rows}

    def model_names(self, repository_ids: Collection[str] | None = None) -> frozenset[str]:
        """The names of the models (`model:<Name>` subjects) the facts of the given repositories, or of every
        repository when None, are about: what claim subjects resolve against."""
        statement = select(func.substr(facts.c.subject, len(MODEL_PREFIX) + 1)).distinct()
        statement = statement.where(facts.c.subject.startswith(MODEL_PREFIX, autoescape=True))
        if repository_ids is not None:
            if not repository_ids:
                return frozenset()
            statement = statement.join(source_files, source_files.c.id == facts.c.source_file_id).where(
                source_files.c.repository_id.in_(bindparam("repository_ids", expanding=True))
            )
            return frozenset(self._connection.execute(statement, {"repository_ids": list(repository_ids)}).scalars())
        return frozenset(self._connection.execute(statement).scalars())

    def facts_about(self, subject: str, repository_ids: Collection[str]) -> list[Fact]:
        """The facts whose subject equals `subject` ignoring case, from the given repositories only."""
        return self._facts_where(func.lower(facts.c.subject) == subject.lower(), repository_ids)

    def facts_of_model(self, model: str, repository_ids: Collection[str]) -> list[Fact]:
        """The facts about a model and about its fields (`model:<Model>`, `field:<Model>.<field>`), ignoring case,
        from the given repositories only."""
        about = or_(
            func.lower(facts.c.subject) == f"{MODEL_PREFIX}{model.lower()}",
            func.lower(facts.c.subject).startswith(f"field:{model.lower()}.", autoescape=True),
        )
        return self._facts_where(about, repository_ids)

    def _facts_where(self, condition: Any, repository_ids: Collection[str]) -> list[Fact]:
        if not repository_ids:
            return []
        statement = (
            select(
                facts.c.identity,
                facts.c.subject,
                facts.c.predicate,
                facts.c.value,
                facts.c.kind,
                facts.c.line_start,
                facts.c.line_end,
                source_files.c.repository_id,
                source_files.c.commit,
                source_files.c.path,
            )
            .join(source_files, source_files.c.id == facts.c.source_file_id)
            .where(condition, source_files.c.repository_id.in_(bindparam("repository_ids", expanding=True)))
            .order_by(facts.c.subject, facts.c.predicate, facts.c.id)
        )
        rows = self._connection.execute(statement, {"repository_ids": list(repository_ids)}).all()
        grouped: dict[str, list[Row[Any]]] = {}
        for row in rows:
            grouped.setdefault(row.identity, []).append(row)
        return [_fact_of(group) for group in grouped.values()]

    def replace_conventions(self, repository_id: str, repository_conventions: Sequence[Convention]) -> None:
        """Atomically swaps all conventions of a repository for `repository_conventions`."""
        require_repository_id(repository_id)
        if any(item.repository != repository_id for item in repository_conventions):
            raise ValueError("a convention belongs to the repository it is stored under")
        with self._connection.begin_nested():
            self._connection.execute(delete(conventions).where(conventions.c.repository_id == repository_id))
            if repository_conventions:
                self._connection.execute(
                    insert(conventions),
                    [
                        {
                            "repository_id": repository_id,
                            "role": item.subject.removeprefix(CONVENTION_PREFIX),
                            "expected": item.value,
                            "support": item.support,
                            "total": item.total,
                            "exceptions": [exception_to_json(entry) for entry in item.exceptions],
                            "evidence": [evidence_to_json(entry) for entry in item.evidence],
                        }
                        for item in repository_conventions
                    ],
                )

    def conventions_of(self, repository_ids: Collection[str]) -> list[Convention]:
        """The conventions of the given repositories only."""
        if not repository_ids:
            return []
        rows = self._connection.execute(
            select(conventions)
            .where(conventions.c.repository_id.in_(bindparam("repository_ids", expanding=True)))
            .order_by(conventions.c.repository_id, conventions.c.role),
            {"repository_ids": list(repository_ids)},
        )
        return [
            Convention(
                subject=f"{CONVENTION_PREFIX}{row.role}",
                repository=row.repository_id,
                value=row.expected,
                support=row.support,
                total=row.total,
                exceptions=_exceptions(row.exceptions),
                evidence=_evidence(row.evidence),
            )
            for row in rows
        ]

    def start_build(self, repository_id: str, kind: BuildKind, from_commit: str | None, to_commit: str) -> int:
        """Records a running build and returns its id."""
        require_repository_id(repository_id)
        result = self._connection.execute(
            insert(builds)
            .values(
                repository_id=repository_id,
                kind=kind.value,
                from_commit=from_commit,
                to_commit=to_commit,
                status=BuildStatus.RUNNING.value,
            )
            .returning(builds.c.id)
        )
        return int(result.scalar_one())

    def finish_build(self, build_id: int, error: str | None = None) -> None:
        """Marks a running build succeeded, or failed with `error`."""
        status = BuildStatus.SUCCEEDED if error is None else BuildStatus.FAILED
        result = self._connection.execute(
            update(builds)
            .where(builds.c.id == build_id, builds.c.status == BuildStatus.RUNNING.value)
            .values(status=status.value, finished_at=func.clock_timestamp(), error=error)
        )
        if result.rowcount == 0:
            raise ValueError(f"build {build_id} is not a running build")

    def record_diagnostics(self, build_id: int, diagnostics: Sequence[Diagnostic]) -> None:
        """Keeps what the parsers could not read during a build, under that build."""
        if diagnostics:
            self._connection.execute(
                insert(build_diagnostics),
                [
                    {"build_id": build_id, "path": item.path, "line": item.line, "message": item.message}
                    for item in diagnostics
                ],
            )

    def diagnostics_of(self, build_id: int) -> list[Diagnostic]:
        """The diagnostics recorded for a build, in the order they were recorded."""
        rows = self._connection.execute(
            select(build_diagnostics.c.path, build_diagnostics.c.line, build_diagnostics.c.message)
            .where(build_diagnostics.c.build_id == build_id)
            .order_by(build_diagnostics.c.id)
        )
        return [Diagnostic(row.path, row.line, row.message) for row in rows]

    def latest_successful_builds(self, repository_ids: Collection[str]) -> dict[str, Build]:
        """The most recently finished successful build of each given repository that has one."""
        if not repository_ids:
            return {}
        rows = self._connection.execute(
            select(builds)
            .where(
                builds.c.status == BuildStatus.SUCCEEDED.value,
                builds.c.repository_id.in_(bindparam("repository_ids", expanding=True)),
            )
            .distinct(builds.c.repository_id)
            .order_by(builds.c.repository_id, builds.c.finished_at.desc().nulls_last(), builds.c.id.desc()),
            {"repository_ids": list(repository_ids)},
        )
        return {
            row.repository_id: Build(
                id=row.id,
                repository_id=row.repository_id,
                kind=BuildKind(row.kind),
                from_commit=row.from_commit,
                to_commit=row.to_commit,
                status=BuildStatus(row.status),
                started_at=row.started_at,
                finished_at=row.finished_at,
                error=row.error,
            )
            for row in rows
        }

    def repositories_with_failed_last_build(self, repository_ids: Collection[str]) -> frozenset[str]:
        """The given repositories whose most recent finished build failed (a running build does not count)."""
        if not repository_ids:
            return frozenset()
        rows = self._connection.execute(
            select(builds.c.repository_id, builds.c.status)
            .where(
                builds.c.status != BuildStatus.RUNNING.value,
                builds.c.repository_id.in_(bindparam("repository_ids", expanding=True)),
            )
            .distinct(builds.c.repository_id)
            .order_by(builds.c.repository_id, builds.c.finished_at.desc().nulls_last(), builds.c.id.desc()),
            {"repository_ids": list(repository_ids)},
        )
        return frozenset(row.repository_id for row in rows if row.status == BuildStatus.FAILED.value)

    def _lock_file(self, source: SourceFile) -> int:
        """Inserts or updates the file's row, which also locks it until the transaction ends."""
        values = {"commit": source.commit, "content_hash": source.content_hash, "parser": source.parser}
        statement = (
            pg_insert(source_files)
            .values(repository_id=source.repository_id, path=source.path, **values)
            .on_conflict_do_update(
                constraint="source_files_repository_path_key", set_={**values, "indexed_at": func.now()}
            )
            .returning(source_files.c.id)
        )
        return int(self._connection.execute(statement).scalar_one())


def _evidence_in(source: SourceFile, fact: Fact) -> list[Evidence]:
    here = [item for item in fact.evidence if item.repository == source.repository_id and item.path == source.path]
    if not here:
        raise ValueError(f"fact {fact.subject!r} has no evidence in {source.path!r}")
    return here


def _fact_of(rows: list[Row[Any]]) -> Fact:
    first = rows[0]
    return Fact(
        subject=first.subject,
        predicate=first.predicate,
        value=first.value,
        kind=Kind(first.kind),
        evidence=tuple(
            Evidence(
                repository=row.repository_id,
                commit=row.commit,
                path=row.path,
                line_start=row.line_start,
                line_end=row.line_end,
            )
            for row in rows
        ),
    )


def _evidence(data: object) -> tuple[Evidence, ...]:
    if not isinstance(data, list):
        raise SerialisationError("stored evidence is not a list")
    return tuple(evidence_from_json(item) for item in data)


def _exceptions(data: object) -> tuple[ConventionException, ...]:
    if not isinstance(data, list):
        raise SerialisationError("stored exceptions are not a list")
    return tuple(exception_from_json(item) for item in data)
