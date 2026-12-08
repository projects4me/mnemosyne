"""Feedback (D-014): what happened to one suggestion Clio made."""

from dataclasses import dataclass
from enum import StrEnum


class Mode(StrEnum):
    ASK = "ask"
    REVIEW = "review"
    PROACTIVE = "proactive"


class Outcome(StrEnum):
    ACCEPTED = "accepted"
    EDITED = "edited"
    REJECTED = "rejected"
    EXPIRED = "expired"  # nobody answered the suggestion; stored, never mined


@dataclass(frozen=True)
class Feedback:
    """The outcome as Clio sent it; `suggested` and `kept` are the only text of the doc that arrives."""

    suggestion_id: str
    project_id: str
    doc_id: str
    mode: Mode
    outcome: Outcome
    grounded: bool
    suggested: str
    kept: str
