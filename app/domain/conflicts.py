"""Conflicts: two statements about one subject that cannot both be true (decision D-013, docs/contract.md).

A conflict shows both sides with their evidence and never says which one is right: a claim keeps its source, offsets
and quote (D-012), a fact its code evidence (D-005).
"""

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeAlias

from app.domain.claims import Claim, ClaimPredicate
from app.domain.facts import Fact

Side: TypeAlias = Claim | Fact

# has_field against lacks_field is one statement read two ways, so those two claims can conflict.
_FIELD_PRESENCE = frozenset({ClaimPredicate.HAS_FIELD, ClaimPredicate.LACKS_FIELD})


class ConflictKind(StrEnum):
    CLAIM_VS_FACT = "claim_vs_fact"
    CLAIM_VS_CLAIM = "claim_vs_claim"


@dataclass(frozen=True)
class Conflict:
    """A claim against a code fact (claim first, fact second), or two claims (in identity order, so the same pair
    always reads the same way whichever was found first)."""

    kind: ConflictKind
    subject: str
    predicate: ClaimPredicate
    sides: tuple[Side, Side]

    def __post_init__(self) -> None:
        first, second = self.sides
        if not self.subject:
            raise ValueError("a conflict needs a subject")
        if self.kind is ConflictKind.CLAIM_VS_FACT:
            if not isinstance(first, Claim) or not isinstance(second, Fact):
                raise ValueError("a claim_vs_fact conflict has a claim side and then a fact side")
            if first.predicate is not self.predicate:
                raise ValueError("a claim_vs_fact conflict has the predicate of its claim")
            return
        if not isinstance(first, Claim) or not isinstance(second, Claim):
            raise ValueError("a claim_vs_claim conflict has two claim sides")
        if first.identity == second.identity:
            raise ValueError("a claim does not conflict with itself")
        if not self._same_statement(first.predicate, second.predicate):
            raise ValueError("the two claims of a conflict make the same kind of statement")
        if second.identity < first.identity:
            object.__setattr__(self, "sides", (second, first))

    def _same_statement(self, first: ClaimPredicate, second: ClaimPredicate) -> bool:
        if self.predicate is ClaimPredicate.HAS_FIELD:
            return {first, second} == _FIELD_PRESENCE
        return first is second is self.predicate

    @property
    def identity(self) -> str:
        """Stable id: the same two sides in conflict over the same subject and predicate have the same id."""
        canonical = json.dumps(
            [self.kind.value, self.subject, self.predicate.value, [side.identity for side in self.sides]],
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
