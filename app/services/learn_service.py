"""Use case: take the outcome of a Clio suggestion (POST /learn, D-014).

The caller must be a member of the project sent; nothing else about the doc is checked, so learn cannot be used to
probe for docs (D-011). A suggestion id is stored once: the same body again is a retry, a different body a conflict.
"""

from dataclasses import dataclass
from typing import Protocol

from app.domain.feedback import Feedback, Outcome
from app.services.access import Caller


class NotAMember(Exception):
    """The caller is not a member of the project."""


class PayloadTooLarge(ValueError):
    """A `suggested` or `kept` text is longer than the limit."""


class InvalidOutcome(ValueError):
    """`kept` does not fit the outcome."""


class InvalidText(ValueError):
    """A text has a character the store cannot hold (NUL or an unpaired surrogate)."""


class IdempotencyConflict(Exception):
    """The suggestion id was already sent with a different body."""


class FeedbackWriter(Protocol):
    def add(self, item: Feedback, caller_sub: str | None) -> Feedback | None:
        """Stores the item; returns the already stored one for that suggestion id, or None when it was stored."""
        ...


@dataclass(frozen=True)
class Learned:
    suggestion_id: str
    duplicate: bool


class LearnService:
    def __init__(self, writer: FeedbackWriter, max_chars: int) -> None:
        self._writer = writer
        self._max_chars = max_chars

    def learn(self, caller: Caller, item: Feedback) -> Learned:
        if item.project_id not in caller.project_ids:
            raise NotAMember
        for name, text in (("suggested", item.suggested), ("kept", item.kept)):
            if len(text) > self._max_chars:
                raise PayloadTooLarge(f"{name} is longer than {self._max_chars} characters.")
        for name, text in (("suggested", item.suggested), ("kept", item.kept)):
            if "\x00" in text or not self._encodable(text):
                raise InvalidText(f"{name} has a character that cannot be stored.")
        self._check_outcome(item)
        existing = self._writer.add(item, caller.sub)
        if existing is None:
            return Learned(item.suggestion_id, duplicate=False)
        if existing != item:
            raise IdempotencyConflict
        return Learned(item.suggestion_id, duplicate=True)

    @staticmethod
    def _encodable(text: str) -> bool:
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            return False
        return True

    @staticmethod
    def _check_outcome(item: Feedback) -> None:
        same = item.kept == item.suggested
        if item.outcome is Outcome.ACCEPTED and not same:
            raise InvalidOutcome("An accepted suggestion keeps the suggested text.")
        if item.outcome is Outcome.EDITED and same:
            raise InvalidOutcome("An edited suggestion keeps different text.")
        if item.outcome is Outcome.REJECTED and item.kept:
            raise InvalidOutcome("A rejected suggestion keeps no text.")
        if item.outcome is Outcome.EXPIRED and item.kept:
            raise InvalidOutcome("An expired suggestion keeps no text.")
