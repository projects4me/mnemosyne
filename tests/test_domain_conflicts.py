"""The conflict type (D-013): the shape of its sides, their order and the stable identity."""

from typing import Any

import pytest

from app.domain.claims import ClaimPredicate
from app.domain.conflicts import Conflict, ConflictKind
from tests.conflict_helpers import fact, has, lacks, typed

CLAIM = has("Wiki", "locked", "doc-a")
OTHER = lacks("Wiki", "locked", "doc-b")
FACT = fact("model:Wiki", "has_field", {"field": "locked"})
VS_FACT, VS_CLAIM = ConflictKind.CLAIM_VS_FACT, ConflictKind.CLAIM_VS_CLAIM
HAS = ClaimPredicate.HAS_FIELD


@pytest.mark.parametrize(
    ("kind", "subject", "predicate", "sides"),
    [
        (VS_FACT, "", HAS, (CLAIM, FACT)),
        (VS_FACT, "model:Wiki", HAS, (FACT, CLAIM)),
        (VS_FACT, "model:Wiki", HAS, (CLAIM, OTHER)),
        (VS_FACT, "model:Wiki", ClaimPredicate.LACKS_FIELD, (CLAIM, FACT)),
        (VS_CLAIM, "model:Wiki", HAS, (CLAIM, FACT)),
        (VS_CLAIM, "model:Wiki", HAS, (FACT, CLAIM)),
        (VS_CLAIM, "model:Wiki", HAS, (CLAIM, CLAIM)),
        (VS_CLAIM, "model:Wiki", HAS, (CLAIM, has("Wiki", "locked", "doc-c"))),
        (VS_CLAIM, "model:Wiki", ClaimPredicate.FIELD_TYPE, (CLAIM, OTHER)),
        (VS_CLAIM, "model:Wiki", ClaimPredicate.FIELD_TYPE, (CLAIM, typed("Wiki", "locked", "int"))),
    ],
)
def test_a_conflict_must_have_sides_that_fit_its_kind_and_predicate(
    kind: ConflictKind, subject: str, predicate: ClaimPredicate, sides: tuple[Any, Any]
) -> None:
    with pytest.raises(ValueError):
        Conflict(kind, subject, predicate, sides)


def test_two_claims_are_kept_in_identity_order_so_the_pair_has_one_identity() -> None:
    forward = Conflict(VS_CLAIM, "model:Wiki", HAS, (CLAIM, OTHER))
    backward = Conflict(VS_CLAIM, "model:Wiki", HAS, (OTHER, CLAIM))
    assert forward == backward
    assert forward.sides[0].identity < forward.sides[1].identity
    assert forward.identity == backward.identity


def test_two_types_of_one_field_make_a_valid_conflict() -> None:
    first, second = typed("Wiki", "locked", "bool", "doc-a"), typed("Wiki", "locked", "int", "doc-b")
    conflict = Conflict(VS_CLAIM, first.subject, ClaimPredicate.FIELD_TYPE, (first, second))
    assert sorted(side.identity for side in conflict.sides) == sorted([first.identity, second.identity])


def test_the_identity_depends_on_the_kind_subject_predicate_and_sides() -> None:
    base = Conflict(VS_FACT, "model:Wiki", HAS, (CLAIM, FACT))
    other_fact = fact("model:Wiki", "has_field", {"field": "locked", "present": False})
    assert base.identity == Conflict(VS_FACT, "model:Wiki", HAS, (CLAIM, FACT)).identity
    assert base.identity != Conflict(VS_FACT, "model:wiki", HAS, (CLAIM, FACT)).identity
    assert base.identity != Conflict(VS_FACT, "model:Wiki", HAS, (CLAIM, other_fact)).identity
