"""Token diff of a suggestion and the kept text (D-014)."""

from app.learn.diff import diff, tokenize, words


def pairs(suggested: str, kept: str) -> set[tuple[str, str]]:
    return set(diff(suggested, kept).pairs)


def test_identical_texts_substitute_nothing_and_keep_every_word() -> None:
    result = diff("| `isDeleted` | boolean |", "| `isDeleted` | boolean |")

    assert result.substitutions == ()
    assert result.unchanged == {"isDeleted", "boolean"}


def test_a_replaced_identifier_is_a_substitution_with_its_offsets() -> None:
    suggested = "| `createdAt` | timestamp |"
    kept = "| `dateCreated` | timestamp |"

    (change,) = diff(suggested, kept).substitutions

    assert (change.source, change.target) == ("createdAt", "dateCreated")
    assert suggested[change.suggested_offset :].startswith("createdAt")
    assert kept[change.kept_offset :].startswith("dateCreated")


def test_replaced_runs_with_as_many_words_pair_in_order() -> None:
    assert pairs("`isDeleted` boolean, `createdBy` varchar", "`deleted` boolean, `createdUser` varchar") == {
        ("isDeleted", "deleted"),
        ("createdBy", "createdUser"),
    }
    assert pairs("the createdBy field", "the createdUser column") == {
        ("createdBy", "createdUser"),
        ("field", "column"),
    }


def test_an_insertion_substitutes_nothing() -> None:
    assert pairs("The contact has a name.", "The contact has a name and an email.") == set()


def test_a_deletion_substitutes_nothing() -> None:
    assert pairs("The contact has a name and an email.", "The contact has a name.") == set()


def test_a_replacement_with_a_different_number_of_words_substitutes_nothing() -> None:
    assert pairs("set createdAt now", "set the creation time now") == set()


def test_a_reorder_substitutes_nothing() -> None:
    assert pairs("name email phone", "phone name email") == set()
    assert pairs("name email", "email name") == set()


def test_whitespace_changes_are_no_change() -> None:
    result = diff("| `deleted` |  boolean |\n", "|   `deleted` | boolean |\r\n\n")

    assert result.substitutions == ()
    assert result.unchanged == {"deleted", "boolean"}


def test_numbers_are_not_words_and_punctuation_is_not_a_word() -> None:
    assert pairs("varchar(255)", "varchar(100)") == set()
    assert words("a.b_c (12) é") == {"a", "b_c", "é"}


def test_texts_are_compared_after_unicode_normalisation() -> None:
    assert pairs("café name", "café name") == set()
    assert [token.text for token in tokenize("x = y")] == ["x", "=", "y"]


def test_an_old_word_still_as_common_is_not_substituted() -> None:
    """Only an old word that lost occurrences, replaced by a new word that gained some, is a substitution."""
    assert pairs("x a y a", "x b y a") == {("a", "b")}
    assert pairs("a x b", "b x a") == set()
