"""Which names in a markdown or HTML draft are candidates, and where they stand."""

import time

import pytest

from app.services.draft_identifiers import extract_identifiers


def names(draft: str) -> list[str]:
    return [item.name for item in extract_identifiers(draft)]


def test_prose_is_never_a_candidate() -> None:
    assert names("Set the isDeleted flag when createdAt is empty.") == []


def test_code_spans_count() -> None:
    assert names("Add `isDeleted` and ``createdAt`` to the model.") == ["isDeleted", "createdAt"]


def test_code_blocks_count_with_every_name_in_them() -> None:
    draft = "Intro\n```sql\nCREATE TABLE t (isDeleted BOOLEAN);\n```\nisDeleted in prose"
    assert names(draft) == ["CREATE", "TABLE", "t", "isDeleted", "BOOLEAN"]


def test_an_unclosed_block_runs_to_the_end() -> None:
    assert names("~~~\ncreatedAt") == ["createdAt"]


def test_table_cells_with_one_name_count_but_sentences_do_not() -> None:
    draft = "| Field | Note |\n|---|---|\n| isDeleted | the isDeleted flag |\n| `createdAt` | x y |\n"
    assert names(draft) == ["Field", "Note", "isDeleted", "createdAt"]


def test_a_cell_in_backticks_is_found_once() -> None:
    assert names("| `createdAt` | string |") == ["createdAt", "string"]


def test_html_code_pre_and_cells_count_and_other_tags_do_not() -> None:
    draft = "<p>isDeleted</p><code>createdAt</code><table><tr><td><b>deletedAt</b></td></tr></table><pre>x_y</pre>"
    assert names(draft) == ["createdAt", "deletedAt", "x_y"]


def test_position_is_offset_line_and_column() -> None:
    [first, second] = extract_identifiers("Text\n\n  `isDeleted` and `createdAt`")
    assert (first.offset, first.line, first.column) == (9, 3, 4)
    assert (second.line, second.column) == (3, 20)


def test_nothing_in_an_empty_draft() -> None:
    assert extract_identifiers("") == []


@pytest.mark.parametrize("draft", ["<td>" * 25000, "<" * 100000, "`" * 100000, "`a``b```" * 12000])
def test_hostile_drafts_are_scanned_in_linear_time(draft: str) -> None:
    started = time.monotonic()
    extract_identifiers(draft)
    assert time.monotonic() - started < 2


def test_html_cell_with_prose_is_not_a_candidate() -> None:
    names = [item.name for item in extract_identifiers("<td>the isDeleted flag</td><td> isDeleted </td>")]
    assert names == ["isDeleted"]
