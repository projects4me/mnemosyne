import pytest

from app.conventions.casing import CASING_SUBJECT, FieldCasingMiner, casing_of
from app.domain.facts import Evidence
from tests.convention_helpers import COMMIT, field, model, repository


@pytest.mark.parametrize(
    ("name", "casing"),
    [
        ("id", None),
        ("name2", None),
        ("dateCreated", "camelCase"),
        ("chatRoomId", "camelCase"),
        ("user_id", "snake_case"),
        ("previous_client_secret", "snake_case"),
        ("ParentId", "PascalCase"),
        ("ID", "PascalCase"),
        ("user-id", "other"),
        ("_hidden", "other"),
    ],
)
def test_casing_of(name: str, casing: str | None) -> None:
    assert casing_of(name) == casing


def test_the_dominant_casing_with_its_exceptions() -> None:
    repo = repository(
        model("Beta", field("userId", line=5), field("client_id", line=20), field("id")),
        model("Alpha", field("dateCreated", line=7), field("chatRoomId", line=12)),
    )
    convention = FieldCasingMiner(0.5).mine(repo)
    assert convention is not None
    assert convention.subject == CASING_SUBJECT
    assert convention.value == {"casing": "camelCase"}
    assert (convention.support, convention.total) == (3, 4)
    assert [(item.subject, item.value) for item in convention.exceptions] == [
        ("field:Beta.client_id", {"field": "client_id", "casing": "snake_case"})
    ]
    assert convention.exceptions[0].evidence == (Evidence("repo", COMMIT, "app/metadata/model/Beta.php", 20, 24),)
    assert [item.line_start for item in convention.evidence] == [12, 7, 5]


def test_a_tie_goes_to_camel_case() -> None:
    repo = repository(model("A", field("userId"), field("user_id")))
    convention = FieldCasingMiner(0.5).mine(repo)
    assert convention is not None
    assert convention.value == {"casing": "camelCase"}


def test_no_casing_convention_without_names_that_show_one() -> None:
    assert FieldCasingMiner(0.5).mine(repository()) is None
    assert FieldCasingMiner(0.5).mine(repository(model("A", field("id"), field("name")))) is None


def test_below_the_minimum_support_there_is_no_casing_convention() -> None:
    repo = repository(model("A", field("userId"), field("user_id"), field("UserName")))
    assert FieldCasingMiner(0.34).mine(repo) is None
    assert FieldCasingMiner(0.33).mine(repo) is not None


def test_the_evidence_is_a_sample_of_five() -> None:
    repo = repository(model("A", *(field(f"field{index}Id", line=index + 1) for index in range(7))))
    convention = FieldCasingMiner(0.5).mine(repo)
    assert convention is not None
    assert (convention.support, len(convention.evidence)) == (7, 5)
