"""The claim store (D-012): the claims read from Gaia records and repository decision records (`claims`) and the log
of the builds that keep the Gaia claims in step with the source copy (`claim_builds`).

A Gaia claim is kept under the `gaia_sources` row it was read from, so a build replaces exactly the claims of the
sources that changed; a decision claim is kept under its repository. Like the other stores, it works on a connection
the caller opened and owns the transaction of.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Column,
    Connection,
    DateTime,
    Identity,
    Integer,
    MetaData,
    Row,
    Table,
    Text,
    and_,
    delete,
    func,
    insert,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.domain.claims import Claim, ClaimPredicate, SourceRef, SourceType
from app.domain.sources import RecordKey
from app.repositories.credential_store import require_repository_id
from app.repositories.fact_store import BuildKind, BuildStatus

metadata = MetaData()

claims = Table(
    "claims",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("identity", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("predicate", Text, nullable=False),
    Column("value", JSONB, nullable=False),
    Column("quote", Text, nullable=False),
    Column("source_type", Text, nullable=False),
    Column("source_id", Text, nullable=True),
    Column("source_field", Text, nullable=False),
    Column("offset_start", Integer, nullable=False),
    Column("offset_end", Integer, nullable=False),
    Column("project_id", Text, nullable=True),
    Column("repository_id", Text, nullable=True),
    Column("path", Text, nullable=True),
    Column("record_type", Text, nullable=True),
    Column("record_id", Text, nullable=True),
    Column("indexed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

claim_builds = Table(
    "claim_builds",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("kind", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("finished_at", DateTime(timezone=True), nullable=True),
    Column("error", Text, nullable=True),
    Column("models", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
)


@dataclass(frozen=True)
class StoredClaim:
    """A claim with the time it was stored (`indexed_at`)."""

    claim: Claim
    indexed_at: datetime


class ClaimStore:
    """Replaces and reads claims and records the Gaia claim builds."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def replace_repository_claims(self, repository_id: str, repository_claims: Sequence[Claim]) -> None:
        """Swaps the decision-record claims of the repository for `repository_claims`."""
        require_repository_id(repository_id)
        if any(claim.source.type is not SourceType.DECISION for claim in repository_claims):
            raise ValueError("a repository holds decision-record claims only")
        self._connection.execute(delete(claims).where(claims.c.repository_id == repository_id))
        self._insert(repository_claims, {"repository_id": repository_id})

    def replace_record_claims(self, record: RecordKey, record_claims: Sequence[Claim]) -> None:
        """Swaps the claims read from one Gaia source row for `record_claims` (none drops them)."""
        if any(claim.source.type is SourceType.DECISION for claim in record_claims):
            raise ValueError("a Gaia record holds no decision-record claims")
        self._connection.execute(
            delete(claims).where(claims.c.record_type == record.type, claims.c.record_id == record.gaia_id)
        )
        self._insert(record_claims, {"record_type": record.type, "record_id": record.gaia_id})

    def delete_gaia_claims(self) -> int:
        """Removes every claim read from a Gaia record (a full claim build starts from nothing)."""
        return self._connection.execute(delete(claims).where(claims.c.record_type.is_not(None))).rowcount

    def gaia_claims(self) -> list[Claim]:
        """Every claim read from a Gaia record, in a stable order."""
        return self._claims(claims.c.record_type.is_not(None))

    def repository_claims(self, repository_id: str) -> list[Claim]:
        """The decision-record claims of one repository, in a stable order."""
        return self._claims(claims.c.repository_id == repository_id)

    def visible_claims(
        self,
        model: str,
        project_ids: Mapping[str, Collection[str]],
        fields: Mapping[str, Collection[str]],
        repository_ids: Collection[str],
    ) -> list[StoredClaim]:
        """The claims about `model` and its fields (ignoring case) that the caller sees, filtered in SQL: a Gaia claim
        when its source type, field and project are all allowed (D-011), a decision-record claim when its repository
        is in `repository_ids`. Anything else is not read at all."""
        allowed = [
            and_(
                claims.c.source_type == source_type,
                claims.c.source_field.in_(list(names)),
                claims.c.project_id.in_(list(project_ids[source_type])),
            )
            for source_type, names in fields.items()
            if names and project_ids.get(source_type)
        ]
        if repository_ids:
            allowed.append(claims.c.repository_id.in_(list(repository_ids)))
        if not allowed:
            return []
        about = or_(
            func.lower(claims.c.subject) == f"model:{model.lower()}",
            func.lower(claims.c.subject).startswith(f"field:{model.lower()}.", autoescape=True),
        )
        rows = self._connection.execute(
            select(claims).where(about, or_(*allowed)).order_by(claims.c.subject, claims.c.identity, claims.c.id)
        ).all()
        return [StoredClaim(_claim_of(row), row.indexed_at) for row in rows]

    def last_build_failed(self) -> bool:
        """Whether the most recent finished claim build failed (a running build does not count)."""
        status = self._connection.execute(
            select(claim_builds.c.status)
            .where(claim_builds.c.status != BuildStatus.RUNNING.value)
            .order_by(claim_builds.c.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        return status == BuildStatus.FAILED.value

    def last_successful_build_at(self) -> datetime | None:
        """When the latest successful claim build finished; None when none has."""
        return self._connection.execute(
            select(claim_builds.c.finished_at)
            .where(claim_builds.c.status == BuildStatus.SUCCEEDED.value)
            .order_by(claim_builds.c.id.desc())
            .limit(1)
        ).scalar_one_or_none()

    def start_build(self, kind: BuildKind, models: Collection[str] = ()) -> int:
        """Records a running Gaia claim build that resolves subjects against `models` and returns its id."""
        statement = insert(claim_builds).values(
            kind=kind.value, status=BuildStatus.RUNNING.value, models=sorted(models)
        )
        return int(self._connection.execute(statement.returning(claim_builds.c.id)).scalar_one())

    def finish_build(self, build_id: int, error: str | None = None) -> None:
        """Marks a running claim build succeeded, or failed with `error`."""
        status = BuildStatus.SUCCEEDED if error is None else BuildStatus.FAILED
        result = self._connection.execute(
            update(claim_builds)
            .where(claim_builds.c.id == build_id, claim_builds.c.status == BuildStatus.RUNNING.value)
            .values(status=status.value, finished_at=func.clock_timestamp(), error=error)
        )
        if result.rowcount == 0:
            raise ValueError(f"claim build {build_id} is not a running build")

    def last_built_models(self) -> frozenset[str] | None:
        """The model names the latest successful claim build resolved against; None when no build has succeeded."""
        statement = (
            select(claim_builds.c.models)
            .where(claim_builds.c.status == BuildStatus.SUCCEEDED.value)
            .order_by(claim_builds.c.id.desc())
            .limit(1)
        )
        models = self._connection.execute(statement).scalar_one_or_none()
        return None if models is None else frozenset(models)

    def _insert(self, new_claims: Sequence[Claim], owner: dict[str, str]) -> None:
        if not new_claims:
            return
        rows = [
            {
                "identity": claim.identity,
                "subject": claim.subject,
                "predicate": claim.predicate.value,
                "value": claim.value,
                "quote": claim.quote,
                "source_type": claim.source.type.value,
                "source_id": claim.source.gaia_id,
                "source_field": claim.source.field,
                "offset_start": claim.source.offset_start,
                "offset_end": claim.source.offset_end,
                "project_id": claim.source.project_id,
                "path": claim.source.path,
                **owner,
            }
            for claim in new_claims
        ]
        self._connection.execute(insert(claims), rows)

    def _claims(self, condition: Any) -> list[Claim]:
        rows = self._connection.execute(
            select(claims).where(condition).order_by(claims.c.subject, claims.c.identity, claims.c.id)
        ).all()
        return [_claim_of(row) for row in rows]


def _claim_of(row: Row[Any]) -> Claim:
    source = SourceRef(
        SourceType(row.source_type),
        row.source_field,
        row.offset_start,
        row.offset_end,
        row.source_id,
        row.project_id,
        row.path,
    )
    return Claim(row.subject, ClaimPredicate(row.predicate), dict(row.value), row.quote, source)
