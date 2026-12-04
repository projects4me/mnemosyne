import pytest

from app.domain.facts import Evidence, Fact, JsonValue, Kind


def evidence(path: str = "app/metadata/model/Workspace.php", commit: str = "9d2d788", start: int = 52) -> Evidence:
    return Evidence(repository="repo-gaia", commit=commit, path=path, line_start=start, line_end=start + 6)


def deleted_field(*items: Evidence, value: JsonValue = None) -> Fact:
    return Fact(
        subject="model:Workspace",
        predicate="has_field",
        value=value if value is not None else {"field": "deleted", "type": "boolean"},
        kind=Kind.MODEL,
        evidence=items or (evidence(),),
    )


def test_the_same_fact_has_the_same_identity() -> None:
    assert deleted_field().identity == deleted_field().identity
    assert len(deleted_field().identity) == 64


def test_identity_ignores_evidence_order_and_value_key_order() -> None:
    first, second = evidence(), evidence(path="app/metadata/model/Base.php", start=3)
    forward = deleted_field(first, second, value={"field": "deleted", "type": "boolean"})
    backward = deleted_field(second, first, value={"type": "boolean", "field": "deleted"})

    assert forward.identity == backward.identity


def test_identity_ignores_the_commit_and_lines_so_builds_compare() -> None:
    assert deleted_field(evidence(commit="aaa", start=10)).identity == deleted_field(evidence()).identity


def test_identity_changes_with_the_value_or_the_source_path() -> None:
    base = deleted_field().identity

    assert deleted_field(value={"field": "isDeleted", "type": "boolean"}).identity != base
    assert deleted_field(evidence(path="app/metadata/model/Other.php")).identity != base


def test_identity_ignores_duplicate_sources() -> None:
    assert deleted_field(evidence(), evidence(start=1)).identity == deleted_field().identity


@pytest.mark.parametrize(
    ("repository", "commit", "path", "start", "end"),
    [("", "c", "p", 1, 1), ("r", "", "p", 1, 1), ("r", "c", "", 1, 1), ("r", "c", "p", 0, 1), ("r", "c", "p", 5, 4)],
)
def test_evidence_rejects_missing_parts_and_bad_ranges(
    repository: str, commit: str, path: str, start: int, end: int
) -> None:
    with pytest.raises(ValueError):
        Evidence(repository=repository, commit=commit, path=path, line_start=start, line_end=end)


def test_a_single_line_range_is_valid() -> None:
    assert Evidence(repository="r", commit="c", path="p", line_start=5, line_end=5).line_end == 5


def test_a_fact_without_evidence_is_rejected() -> None:
    with pytest.raises(ValueError, match="without evidence"):
        Fact(subject="model:Workspace", predicate="table", value={"table": "workspaces"}, kind=Kind.MODEL, evidence=())


@pytest.mark.parametrize(
    ("subject", "predicate", "kind"),
    [
        ("field:Workspace.deleted", "has_field", Kind.MODEL),
        ("model:", "has_field", Kind.MODEL),
        ("model:Workspace", "field_role", Kind.MODEL),
        ("convention:field_role.soft_delete", "uses", Kind.CONVENTION),
    ],
)
def test_a_fact_outside_the_v1_vocabulary_is_rejected(subject: str, predicate: str, kind: Kind) -> None:
    with pytest.raises(ValueError):
        Fact(subject=subject, predicate=predicate, value=None, kind=kind, evidence=(evidence(),))


@pytest.mark.parametrize(
    ("subject", "predicate", "kind"),
    [
        ("field:Workspace.deleted", "field_role", Kind.FIELD),
        ("relation:Workspace.projects", "target", Kind.RELATION),
        ("decision:docs/architecture/decisions.md#D-005", "status", Kind.DECISION),
    ],
)
def test_each_v1_kind_accepts_its_predicates(subject: str, predicate: str, kind: Kind) -> None:
    assert Fact(subject=subject, predicate=predicate, value="x", kind=kind, evidence=(evidence(),)).kind is kind
