"""The conflict detector (D-013) on hand-built claims and facts: every kind of conflict, and the near misses that must
not be one (synonyms, other spellings of a name, unknown models, a claim against itself)."""

from dataclasses import replace

from app.conflicts.detector import ConflictDetector
from app.conflicts.names import same_name, same_type
from app.domain.claims import Claim, ClaimPredicate
from app.domain.conflicts import Conflict, ConflictKind
from app.domain.facts import Fact
from tests.conflict_helpers import evidence, fact, has, lacks, model_facts, role, typed

DETECTOR = ConflictDetector()
WORKSPACE = model_facts(
    "Workspace",
    ("isArchived", "bool", None),
    ("deleted", "bool", "soft_delete"),
    ("dateCreated", "datetime", "creation_time"),
)


def detect(claims: list[Claim], facts: list[Fact] | None = None) -> tuple[Conflict, ...]:
    return DETECTOR.detect(claims, WORKSPACE if facts is None else facts)


def only(conflicts: tuple[Conflict, ...]) -> Conflict:
    assert len(conflicts) == 1, conflicts
    return conflicts[0]


def fact_side(conflict: Conflict) -> Fact:
    assert conflict.kind is ConflictKind.CLAIM_VS_FACT
    side = conflict.sides[1]
    assert isinstance(side, Fact)
    return side


def test_names_compare_without_case_or_underscores_and_types_through_synonyms() -> None:
    assert same_name("is_archived") == same_name("isArchived") == same_name("IsArchived")
    assert same_type("Boolean") == same_type("bool")
    assert same_type(" INTEGER ") == same_type("int")
    assert same_type("string") == same_type("varchar")
    assert same_type("text") != same_type("varchar")
    assert same_type("decimal(10, 2)") == same_type("Decimal")
    assert same_type("varchar(255)") == same_type("string")


# claim vs fact


def test_a_claimed_field_the_model_lacks_conflicts_with_the_model_evidence() -> None:
    claim = has("Workspace", "projectCount")
    conflict = only(detect([claim]))
    assert (conflict.kind, conflict.subject, conflict.predicate) == (
        ConflictKind.CLAIM_VS_FACT,
        "model:Workspace",
        ClaimPredicate.HAS_FIELD,
    )
    assert conflict.sides[0] == claim
    side = fact_side(conflict)
    assert (side.subject, side.predicate, side.value) == (
        "model:Workspace",
        "has_field",
        {"field": "projectCount", "present": False},
    )
    assert side.evidence == (evidence(10, 47, path="app/metadata/model/Workspace.php"),)


def test_a_field_the_model_has_under_another_spelling_is_no_conflict() -> None:
    assert detect([has("Workspace", "is_archived"), has("workspace", "IsArchived"), has("Workspace", "deleted")]) == ()


def test_a_model_named_in_another_case_is_the_same_model() -> None:
    side = fact_side(only(detect([has("workspace", "memberCount")])))
    assert side.subject == "model:Workspace"


def test_the_missing_field_evidence_spans_each_file_of_the_model() -> None:
    facts = [
        fact("model:Doc", "table", {"table": "docs"}, evidence(5, path="a.php")),
        fact("model:Doc", "has_field", {"field": "title"}, evidence(30, 40, path="a.php")),
        fact("model:Doc", "has_field", {"field": "body"}, evidence(8, 9, path="b.php")),
        fact("model:Doc", "has_field", {"field": "slug"}, evidence(20, path="a.php")),
    ]
    side = fact_side(only(detect([has("Doc", "slugline")], facts)))
    assert side.evidence == (evidence(5, 40, path="a.php"), evidence(8, 9, path="b.php"))


def test_each_repository_is_judged_on_its_own_facts() -> None:
    facts = [
        fact("model:Doc", "table", {"table": "docs"}, evidence(5), evidence(5, repository="other")),
        fact("model:Doc", "has_field", {"field": "slug"}, evidence(7, repository="other")),
    ]
    side = fact_side(only(detect([has("Doc", "slug")], facts)))
    assert side.evidence == (evidence(5),)


def test_denying_a_field_the_model_has_conflicts_with_its_has_field_fact() -> None:
    claim = lacks("Workspace", "is_archived")
    side = fact_side(only(detect([claim, lacks("Workspace", "notThere")])))
    assert (side.predicate, side.value) == ("has_field", {"field": "isArchived", "type": "bool"})


def test_another_type_conflicts_and_a_synonym_or_another_case_does_not() -> None:
    conflict = only(detect([typed("Workspace", "deleted", "datetime"), typed("Workspace", "is_archived", "Boolean")]))
    assert (conflict.subject, conflict.predicate) == ("field:Workspace.deleted", ClaimPredicate.FIELD_TYPE)
    assert fact_side(conflict).value == {"type": "bool"}
    assert detect([typed("Workspace", "dateCreated", "DATETIME")]) == ()


def test_a_type_for_a_field_without_a_type_fact_is_no_conflict() -> None:
    assert detect([typed("Workspace", "projectCount", "int")]) == ()


def test_naming_another_field_for_a_role_conflicts_with_the_field_that_has_it() -> None:
    conflict = only(detect([role("Workspace", "creation_time", "createdAt")]))
    assert (conflict.subject, conflict.predicate) == ("model:Workspace", ClaimPredicate.ROLE_NAME)
    side = fact_side(conflict)
    assert (side.subject, side.value) == ("field:Workspace.dateCreated", {"role": "creation_time"})


def test_the_role_field_under_another_spelling_or_a_role_the_model_lacks_is_no_conflict() -> None:
    assert detect([role("Workspace", "creation_time", "date_created"), role("Workspace", "creator", "owner")]) == ()


def test_a_model_the_code_does_not_have_gives_no_claim_vs_fact() -> None:
    claims = [
        has("Notificationrule", "channel"),
        lacks("Notificationrule", "deleted"),
        typed("Notificationrule", "deleted", "int"),
        role("Notificationrule", "creator", "owner"),
    ]
    assert detect(claims) == ()


def test_facts_with_other_shapes_are_ignored() -> None:
    facts = [
        fact("model:Doc", "table", "docs"),
        fact("model:Doc", "has_field", {"name": "title"}),
        fact("field:Doc.title", "type", {"kind": "varchar"}),
        fact("field:Doc.title", "field_role", {"name": "creator"}),
        fact("relation:Doc.owner", "target", {"model": "User"}),
    ]
    claims = [has("Doc", "title"), typed("Doc", "title", "int"), role("Doc", "creator", "owner")]
    assert [conflict.predicate for conflict in detect(claims, facts)] == [ClaimPredicate.HAS_FIELD]


def test_a_has_field_fact_marked_absent_is_not_a_present_field() -> None:
    facts = [*WORKSPACE, fact("model:Workspace", "has_field", {"field": "ghost", "present": False})]
    assert detect([lacks("Workspace", "ghost")], facts) == ()
    assert fact_side(only(detect([has("Workspace", "ghost")], facts))).value == {"field": "ghost", "present": False}


def test_a_parameterised_type_fact_matches_its_base_type() -> None:
    facts = [*WORKSPACE, *model_facts("Invoice", ("price", "decimal(10, 2)", None))]
    assert detect([typed("Invoice", "price", "decimal")], facts) == ()
    assert only(detect([typed("Invoice", "price", "int")], facts)).predicate is ClaimPredicate.FIELD_TYPE


# claim vs claim


def test_has_and_lacks_of_one_field_in_two_records_conflict() -> None:
    first, second = has("Wiki", "locked", "doc-a"), lacks("wiki", "Locked", "doc-b")
    conflict = only(detect([first, second], []))
    assert (conflict.kind, conflict.predicate) == (ConflictKind.CLAIM_VS_CLAIM, ClaimPredicate.HAS_FIELD)
    assert sorted(side.identity for side in conflict.sides) == sorted([first.identity, second.identity])
    assert conflict.subject == conflict.sides[0].subject
    assert conflict.sides[0].identity < conflict.sides[1].identity


def test_two_types_for_one_field_conflict_and_synonyms_do_not() -> None:
    claims = [typed("Upload", "fileSize", "int", "doc-a"), typed("Upload", "fileSize", "varchar", "doc-b")]
    conflict = only(detect(claims, []))
    assert (conflict.subject, conflict.predicate) == ("field:Upload.fileSize", ClaimPredicate.FIELD_TYPE)
    synonyms = [typed("Upload", "done", "bool", "doc-a"), typed("Upload", "done", "Boolean", "doc-b")]
    assert detect(synonyms, []) == ()


def test_two_fields_for_one_role_conflict_and_two_spellings_do_not() -> None:
    claims = [role("Comment", "creator", "createdUser", "doc-a"), role("Comment", "creator", "owner", "doc-b")]
    assert only(detect(claims, [])).predicate is ClaimPredicate.ROLE_NAME
    spellings = [role("Comment", "creator", "createdUser", "doc-a"), role("Comment", "creator", "created_user", "c")]
    assert detect(spellings, []) == ()


def test_claims_that_agree_or_are_about_different_things_do_not_conflict() -> None:
    claims = [
        has("Wiki", "locked", "doc-a"),
        has("Wiki", "locked", "doc-b"),
        has("Wiki", "title", "doc-c"),
        lacks("Wiki", "slug", "doc-d"),
        lacks("Doc", "locked", "doc-e"),
        typed("Wiki", "locked", "bool", "doc-f"),
        typed("Wiki", "title", "varchar", "doc-g"),
        role("Wiki", "creator", "owner", "doc-h"),
        role("Wiki", "modifier", "editor", "doc-i"),
    ]
    assert detect(claims, []) == ()


def test_two_claims_from_one_record_do_not_conflict() -> None:
    assert detect([has("Wiki", "locked"), lacks("Wiki", "locked")], []) == ()


def test_a_claim_never_conflicts_with_itself_or_a_repeat_of_itself() -> None:
    claim = has("Wiki", "locked")
    repeat = replace(claim, source=replace(claim.source, offset_start=50, offset_end=57))
    assert detect([claim, claim, repeat], []) == ()


def test_a_statement_read_twice_from_one_field_keeps_its_first_place() -> None:
    first = has("Wiki", "locked")
    later = replace(first, source=replace(first.source, offset_start=50, offset_end=57))
    conflict = only(detect([later, lacks("Wiki", "locked", "doc-b"), first], []))
    assert first in conflict.sides
    assert later not in conflict.sides


def test_a_claim_can_conflict_with_a_fact_and_with_a_claim_at_once() -> None:
    claims = [has("Workspace", "runsInProgress", "doc-a"), lacks("Workspace", "runsInProgress", "doc-b")]
    kinds = [conflict.kind for conflict in detect(claims)]
    assert kinds == [ConflictKind.CLAIM_VS_CLAIM, ConflictKind.CLAIM_VS_FACT]


def test_the_answer_is_ordered_by_subject_then_kind() -> None:
    claims = [typed("Workspace", "deleted", "int"), has("Workspace", "memberCount"), has("Aaa", "x", "a")]
    claims.append(lacks("Aaa", "x", "b"))
    subjects = [(conflict.subject, conflict.kind.value) for conflict in detect(claims)]
    assert subjects == sorted(subjects)
    assert subjects[0][0] == "field:Workspace.deleted"
