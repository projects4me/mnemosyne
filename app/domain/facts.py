"""Facts and their evidence (decision D-005) and the closed v1 vocabulary of kinds and predicates (docs/contract.md)."""

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeAlias

JsonValue: TypeAlias = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]


class Kind(StrEnum):
    MODEL = "model"
    FIELD = "field"
    RELATION = "relation"
    DECISION = "decision"
    CONVENTION = "convention"


CONVENTION_PREDICATE = "uses"

# The closed v1 vocabulary: a new predicate is a contract change (D-005, docs/contract.md).
PREDICATES: dict[Kind, frozenset[str]] = {
    Kind.MODEL: frozenset({"has_field", "has_relation", "table"}),
    Kind.FIELD: frozenset({"type", "field_role"}),
    Kind.RELATION: frozenset({"relation_type", "target"}),
    Kind.DECISION: frozenset({"title", "status"}),
    Kind.CONVENTION: frozenset({CONVENTION_PREDICATE}),
}


def require_subject_of_kind(subject: str, kind: Kind) -> None:
    """A subject is `<kind>:<name>` with a non-empty name (docs/contract.md)."""
    prefix = f"{kind.value}:"
    if not subject.startswith(prefix) or len(subject) == len(prefix):
        raise ValueError(f"subject {subject!r} is not of the form '{prefix}<name>'")


@dataclass(frozen=True)
class Evidence:
    """The code that shows a fact: lines are 1-based and inclusive (D-005)."""

    repository: str
    commit: str
    path: str
    line_start: int
    line_end: int

    def __post_init__(self) -> None:
        if not self.repository or not self.commit or not self.path:
            raise ValueError("evidence needs a repository, a commit and a path")
        if self.line_start < 1 or self.line_end < self.line_start:
            raise ValueError(f"evidence lines {self.line_start}-{self.line_end} are not a 1-based inclusive range")


def require_evidence(evidence: tuple[Evidence, ...], what: str) -> None:
    if not evidence:
        raise ValueError(f"{what} without evidence is never stored (D-005)")


@dataclass(frozen=True)
class Fact:
    """One statement about the workspace, with the evidence that shows it (D-005).

    Kind `convention` is not a plain fact: it is `app.domain.conventions.Convention`.
    """

    subject: str
    predicate: str
    value: JsonValue
    kind: Kind
    evidence: tuple[Evidence, ...]

    def __post_init__(self) -> None:
        if self.kind is Kind.CONVENTION:
            raise ValueError("a convention is a Convention, not a Fact")
        require_subject_of_kind(self.subject, self.kind)
        if self.predicate not in PREDICATES[self.kind]:
            raise ValueError(f"predicate {self.predicate!r} is not in the v1 vocabulary of kind {self.kind.value!r}")
        require_evidence(self.evidence, "a fact")

    @property
    def identity(self) -> str:
        """Stable id for comparing builds: the same statement drawn from the same files has the same id.

        It hashes subject, predicate, value and the (repository, path) pairs of the evidence. It ignores the
        commit and the line numbers (they move between builds without the fact changing), the order of the
        evidence and the key order of the value.
        """
        sources = sorted({(item.repository, item.path) for item in self.evidence})
        canonical = json.dumps(
            {
                "subject": self.subject,
                "predicate": self.predicate,
                "value": self.value,
                "sources": [list(source) for source in sources],
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
