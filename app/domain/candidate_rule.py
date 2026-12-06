"""Candidate rules (D-014): substitutions people keep making to Clio's suggestions. Hints, never conventions."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class RuleExample:
    """One suggestion that made the substitution: the changed line as suggested and as kept."""

    suggestion_id: str
    doc_id: str
    suggested: str
    kept: str


@dataclass(frozen=True)
class CandidateRule:
    """`source → target` in a project: `support` suggestions made it, `contradictions` kept `source` or undid it."""

    project_id: str
    source: str
    target: str
    support: int
    contradictions: int
    examples: tuple[RuleExample, ...]
    # When the rule was last recomputed; set on rules read back from the store.
    updated_at: datetime | None = None
