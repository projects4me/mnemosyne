"""Conventions: what most subjects of a repository do, with support, total and exceptions (D-005, D-008)."""

from dataclasses import dataclass
from enum import StrEnum

from app.domain.facts import (
    CONVENTION_PREDICATE,
    Evidence,
    JsonValue,
    Kind,
    require_evidence,
    require_subject_of_kind,
)

# A convention's own evidence is a sample of supporting subjects; support/total count all of them (docs/contract.md).
MAX_EVIDENCE_SAMPLE = 5


class FieldRole(StrEnum):
    """The v1 field roles (D-008); a new role is a new decision."""

    SOFT_DELETE = "soft_delete"
    CREATION_TIME = "creation_time"
    CREATOR = "creator"
    MODIFICATION_TIME = "modification_time"
    MODIFIER = "modifier"

    @property
    def convention_subject(self) -> str:
        return f"{Kind.CONVENTION.value}:field_role.{self.value}"


@dataclass(frozen=True)
class ConventionException:
    """A subject the convention applies to that does not follow it, with what it does instead."""

    subject: str
    value: JsonValue
    evidence: tuple[Evidence, ...]

    def __post_init__(self) -> None:
        if not self.subject:
            raise ValueError("a convention exception needs a subject")
        require_evidence(self.evidence, "a convention exception")


@dataclass(frozen=True)
class Convention:
    """A fact of kind `convention` (`convention:<topic>`, predicate `uses`) computed per repository by the build.

    `value` is the expected value (e.g. the field a role uses); `support` of `total` subjects follow it, and
    `exceptions` are the ones that do not.
    """

    subject: str
    repository: str
    value: JsonValue
    support: int
    total: int
    exceptions: tuple[ConventionException, ...]
    evidence: tuple[Evidence, ...]

    def __post_init__(self) -> None:
        require_subject_of_kind(self.subject, Kind.CONVENTION)
        if not self.repository:
            raise ValueError("a convention is computed per repository and needs one (D-008)")
        if not 0 < self.support <= self.total:
            raise ValueError(f"support {self.support} of total {self.total} is not 0 < support <= total")
        if len(self.exceptions) > self.total - self.support:
            raise ValueError(
                f"{len(self.exceptions)} exceptions exceed the {self.total - self.support} subjects not following it"
            )
        require_evidence(self.evidence, "a convention")
        if len(self.evidence) > MAX_EVIDENCE_SAMPLE:
            raise ValueError(f"a convention's evidence is a sample of at most {MAX_EVIDENCE_SAMPLE}")
        if any(item.repository != self.repository for item in self.evidence):
            raise ValueError("a convention's evidence comes from its own repository; they are never merged")

    @property
    def kind(self) -> Kind:
        return Kind.CONVENTION

    @property
    def predicate(self) -> str:
        return CONVENTION_PREDICATE
