"""The claim extractor's rules, readers and diagnostics on small inputs and the malformed fixtures."""

import html as html_module
import re
from pathlib import Path

import pytest

from app.claims.document import BlockKind, TableBlock, TextBlock, decode_text
from app.claims.extractor import MAX_TEXT_LENGTH, ClaimExtractor, ClaimSource, Extraction
from app.claims.html_reader import read_html
from app.claims.markdown_reader import read_markdown
from app.claims.subjects import SubjectNames, singular
from app.conventions.roles import load_lexicon
from app.domain.claims import Claim, SourceType

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "claims"
EXTRACTOR = ClaimExtractor(["Issue", "Milestone", "Project"], load_lexicon())
_BLOCK_END = re.compile(r"</(?:p|h[1-6]|li|td|th|pre|blockquote)>|<br>")


def plain_text(markup: str) -> str:
    """Plain text the way the doc renderer writes it: block texts separated by blank lines."""
    return html_module.unescape(re.sub(r"<[^>]+>", "", _BLOCK_END.sub("\n\n", markup))).strip("\n")


def from_html(markup: str, extractor: ClaimExtractor = EXTRACTOR) -> Extraction:
    source = ClaimSource(
        SourceType.DOC, "plainText", plain_text(markup), html=markup, gaia_id="doc-1", project_id="agaia"
    )
    return extractor.extract(source)


def from_markdown(text: str) -> Extraction:
    return EXTRACTOR.extract(ClaimSource(SourceType.ISSUE, "description", text, gaia_id="7", project_id="agaia"))


def facts(claims: tuple[Claim, ...]) -> list[tuple[str, str, dict[str, object]]]:
    return [(claim.subject, claim.predicate.value, claim.value) for claim in claims]


# Sentence rules


def test_a_has_list_gives_one_has_field_per_field_and_shares_the_sentence_as_quote() -> None:
    extraction = from_html("<p><code>Issue</code> has <code>a</code> (first), <code>b</code>, and <code>c</code>.</p>")
    assert facts(extraction.claims) == [
        ("model:Issue", "has_field", {"field": "a"}),
        ("model:Issue", "has_field", {"field": "b"}),
        ("model:Issue", "has_field", {"field": "c"}),
    ]
    assert {claim.quote for claim in extraction.claims} == {"Issue has a (first), b, and c."}


def test_a_list_stops_at_the_first_item_that_is_not_a_code_span() -> None:
    assert facts(from_html("<p><code>Issue</code> has <code>a</code>, the body, and <code>b</code>.</p>").claims) == [
        ("model:Issue", "has_field", {"field": "a"})
    ]


def test_lacks_forms_and_pronouns_use_the_context() -> None:
    markup = (
        "<h2>Milestone</h2><p>There is no <code>projectId</code> field. "
        "<code>Issue</code> has no <code>x</code> field and no <code>y</code> field. "
        "It has no <code>z</code> field.</p>"
    )
    assert facts(from_html(markup).claims) == [
        ("model:Milestone", "lacks_field", {"field": "projectId"}),
        ("model:Issue", "lacks_field", {"field": "x"}),
        ("model:Issue", "lacks_field", {"field": "y"}),
        ("model:Issue", "lacks_field", {"field": "z"}),
    ]


def test_a_qualified_field_type_needs_no_context_and_a_bare_one_does() -> None:
    markup = "<p><code>Issue.statusId</code> is a varchar. <code>other</code> is an int.</p>"
    assert facts(from_html(markup).claims) == [
        ("field:Issue.statusId", "field_type", {"field": "statusId", "type": "varchar"})
    ]


def test_role_phrases_name_the_role_of_the_next_field_in_their_clause() -> None:
    markup = (
        "<h2>Project</h2><p>The creation time is <code>dateCreated</code>; the creator is <code>createdUser</code>. "
        "It is a soft delete: <code>Project</code> has <code>deleted</code>. "
        "The modifier is <code>dateModified</code>.</p>"
    )
    assert facts(from_html(markup).claims) == [
        ("model:Project", "role_name", {"role": "creation_time", "field": "dateCreated"}),
        ("model:Project", "role_name", {"role": "creator", "field": "createdUser"}),
        ("model:Project", "has_field", {"field": "deleted"}),
    ]


def test_without_a_model_in_context_sentences_give_no_claims() -> None:
    markup = "<h2>Updates</h2><p><code>dev</code> is a branch. The creator is <code>createdUser</code>.</p>"
    assert from_html(markup).claims == ()


def test_names_that_are_not_a_model_or_a_field_give_no_claims() -> None:
    markup = "<p><code>docs/x.md</code> has <code>a</code>. <code>Issue</code> has <code>Upper</code>.</p>"
    assert from_html(markup).claims == ()


def test_the_same_statement_twice_in_one_field_is_one_claim_at_its_first_place() -> None:
    claims = from_html("<p><code>Issue</code> has <code>a</code>. <code>Issue</code> has <code>a</code>.</p>").claims
    assert [(claim.source.offset_start, claim.quote) for claim in claims] == [(0, "Issue has a.")]


def test_a_name_the_text_uses_as_a_model_makes_its_heading_a_model_heading() -> None:
    markup = (
        "<h2>Notificationrule</h2><p><code>muted</code> is a bool.</p>"
        "<p><code>Notificationrule</code> has <code>userId</code>.</p>"
    )
    assert facts(ClaimExtractor([], load_lexicon()).extract(_doc(markup)).claims) == [
        ("field:Notificationrule.muted", "field_type", {"field": "muted", "type": "bool"}),
        ("model:Notificationrule", "has_field", {"field": "userId"}),
    ]


def _doc(markup: str) -> ClaimSource:
    return ClaimSource(SourceType.DOC, "plainText", plain_text(markup), html=markup, gaia_id="d", project_id="p")


# Tables


def test_a_field_table_with_a_type_column_gives_has_field_and_field_type() -> None:
    markup = (
        "<p><strong>Table 1: Issue fields</strong></p><table><tr><th>Name</th><th>Type</th></tr>"
        "<tr><td>subject</td><td>varchar</td></tr><tr><td>Not a field</td><td>text</td></tr>"
        "<tr><td>owner</td><td>varchar(32)</td></tr><tr><td>short</td></tr></table>"
    )
    extraction = from_html(markup)
    assert facts(extraction.claims) == [
        ("model:Issue", "has_field", {"field": "subject"}),
        ("field:Issue.subject", "field_type", {"field": "subject", "type": "varchar"}),
        ("model:Issue", "has_field", {"field": "owner"}),
        ("model:Issue", "has_field", {"field": "short"}),
    ]
    assert extraction.claims[1].quote == "subject\n\nvarchar"


def test_a_table_needs_a_model_heading_and_a_field_column() -> None:
    assert from_html("<h2>Rota</h2><table><tr><th>Name</th></tr><tr><td>alice</td></tr></table>").claims == ()
    extraction = from_html("<h2>Issue</h2><table><tr><th>Week</th></tr><tr><td>a</td></tr></table>")
    assert extraction.claims == ()
    assert "no Field or Name column" in extraction.diagnostics[0].message


def test_a_header_row_wider_than_its_rows_skips_the_missing_cells() -> None:
    markup = "<h2>Issue</h2><table><tr><th>Notes</th><th>Field</th></tr><tr><td>only</td></tr></table>"
    assert from_html(markup).claims == ()


# Markdown and plain record text


def test_markdown_headings_tables_lists_and_code_spans() -> None:
    text = (
        "## Issue\n\n"
        "| Field | Type |\n|---|:---:|\n| `subject` | varchar |\n| title | text |\n\n"
        "- [ ] `Issue` has `wordCount`.\n"
        "- [x] `Issue` has `plainText`.\n"
        "1. `owner` is a varchar.\n"
        "```\n`Issue` has `fenced`.\n```\n"
        "`` `Contact` has `deleted` `` is an example, and `unclosed is not code.\n"
        "**Milestone fields**\n"
        "`Issue` has `a|b`.\n"
    )
    assert facts(from_markdown(text).claims) == [
        ("model:Issue", "has_field", {"field": "title"}),
        ("field:Issue.title", "field_type", {"field": "title", "type": "text"}),
        ("model:Issue", "has_field", {"field": "plainText"}),
        ("field:Issue.owner", "field_type", {"field": "owner", "type": "varchar"}),
    ]


def test_markdown_table_cells_ignore_pipes_in_code_and_quotes_keep_backticks() -> None:
    document = read_markdown("| Field | Note |\n| --- | --- |\n| a | `x|y` |\nno table | here\n")
    table = document.blocks[0]
    assert isinstance(table, TableBlock)
    assert [[document.text[c.start : c.end] for c in row] for row in table.rows] == [["Field", "Note"], ["a", "`x|y`"]]
    claims = from_markdown("# Issue\n`Issue` has `owner`, see ` padded `.").claims
    assert [claim.quote for claim in claims] == ["`Issue` has `owner`, see ` padded `."]


def test_markdown_blocks_kinds_and_a_header_line_without_delimiter_is_prose() -> None:
    document = read_markdown("# Title\n**Caption**\n| a | b |\n- [ ]\n-  \n\n")
    kinds = [block.kind for block in document.blocks if isinstance(block, TextBlock)]
    assert kinds == [BlockKind.HEADING, BlockKind.CAPTION, BlockKind.PROSE]


# The HTML reader


def test_html_blocks_captions_and_code_spans_split_by_inline_marks() -> None:
    markup = (
        "<h1>T</h1><p><strong>Cap</strong></p><ul><li><p><strong>Item</strong></p></li></ul>"
        "<p><code>a<em>b</em></code></p>"
    )
    document = read_html(markup, plain_text(markup))
    blocks = [block for block in document.blocks if isinstance(block, TextBlock)]
    assert [block.kind for block in blocks] == [BlockKind.HEADING, BlockKind.CAPTION, BlockKind.PROSE, BlockKind.PROSE]
    (code,) = blocks[3].code
    assert document.text[code.inner.start : code.inner.end] == "ab"


def test_html_skips_code_blocks_and_unchecked_task_items_and_keeps_checked_ones() -> None:
    markup = (
        "<h2>Issue</h2><pre><code>`Issue` has `x`.</code></pre>"
        '<ul data-type="taskList"><li data-type="taskItem" data-checked="false">'
        "<p><code>Issue</code> has <code>a</code>.</p></li>"
        '<li data-type="taskItem" data-checked="true"><p><code>Issue</code> has <code>b</code>.</p></li></ul>'
    )
    assert facts(from_html(markup).claims) == [("model:Issue", "has_field", {"field": "b"})]


def test_html_whitespace_between_tags_and_void_elements_are_harmless() -> None:
    markup = "<p><code>Issue</code> has <code>a</code><br/></p> <hr><img src='x'>"
    extraction = EXTRACTOR.extract(
        ClaimSource(SourceType.DOC, "plainText", "Issue has a", html=markup, gaia_id="d", project_id="p")
    )
    assert facts(extraction.claims) == [("model:Issue", "has_field", {"field": "a"})]
    assert extraction.diagnostics == ()


def test_html_table_rows_and_cells_outside_a_table_are_plain_blocks() -> None:
    markup = "<tr><td>a</td></tr><table><td>b</td><tr></tr></table>"
    document = read_html(markup, "a\n\nb")
    assert [type(block).__name__ for block in document.blocks] == ["TextBlock", "TextBlock"]


def test_nested_tables_keep_their_own_rows() -> None:
    markup = "<table><tr><td><table><tr><td>inner</td></tr></table></td><td>outer</td></tr></table>"
    document = read_html(markup, "inner\n\nouter")
    rows = [block.rows for block in document.blocks if isinstance(block, TableBlock)]
    assert len(rows) == 2


# Malformed input


def fixture_doc(name: str) -> Extraction:
    return EXTRACTOR.extract(
        ClaimSource(
            SourceType.DOC,
            "plainText",
            (FIXTURES / f"{name}.txt").read_text(encoding="utf-8"),
            html=(FIXTURES / f"{name}.html").read_text(encoding="utf-8"),
            gaia_id=name,
            project_id="agaia",
        )
    )


def test_broken_html_gives_diagnostics_and_the_claims_it_could_still_read() -> None:
    extraction = fixture_doc("broken")
    assert facts(extraction.claims) == [
        ("model:Issue", "has_field", {"field": "subject"}),
        ("model:Issue", "has_field", {"field": "owner"}),
        ("field:Issue.owner", "field_type", {"field": "owner", "type": "varchar"}),
    ]
    messages = [d.message for d in extraction.diagnostics]
    assert "unparsable HTML: </div> closes no open element" in messages
    assert "unparsable HTML: <b> is not closed before </p>" in messages
    assert "unparsable HTML: <ul> is never closed" in messages
    assert any("is not in the plain text" in message for message in messages)


def test_a_table_without_a_header_row_gives_a_diagnostic_and_no_claims() -> None:
    extraction = fixture_doc("table_without_header")
    assert extraction.claims == ()
    assert [d.offset for d in extraction.diagnostics] == [9]


def test_a_sentence_too_long_to_quote_gives_a_diagnostic_and_the_rest_is_read() -> None:
    extraction = fixture_doc("huge_sentence")
    assert facts(extraction.claims) == [("field:Issue.owner", "field_type", {"field": "owner", "type": "varchar"})]
    assert [d.message for d in extraction.diagnostics] == [
        "sentence longer than 300 characters; no claims read from it"
    ]


def test_a_huge_text_is_not_read() -> None:
    extraction = from_markdown("# Issue\n`Issue` has `a`.\n" + "x" * MAX_TEXT_LENGTH)
    assert extraction.claims == ()
    assert "not read" in extraction.diagnostics[0].message


def test_non_utf8_bytes_are_reported_and_the_valid_lines_still_read() -> None:
    text, diagnostic = decode_text((FIXTURES / "non_utf8.md").read_bytes())
    assert diagnostic is not None and "not valid UTF-8 from byte 27" in diagnostic.message
    extraction = EXTRACTOR.extract(ClaimSource(SourceType.DECISION, "body", text, path="docs/d.md"))
    assert facts(extraction.claims) == [("model:Issue", "has_field", {"field": "owner"})]
    assert decode_text(b"ok") == ("ok", None)


def test_a_source_no_claim_could_point_at_is_refused() -> None:
    with pytest.raises(ValueError, match="Gaia id"):
        ClaimSource(SourceType.ISSUE, "description", "text")


# Subjects


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("Workspaces", "Workspace"),
        ("Categories", "Category"),
        ("CATEGORIES", "CATEGORY"),
        ("Addresses", "Address"),
        ("Status", "Status"),
        ("Class", "Class"),
        ("Analysis", "Analysis"),
        ("Docs", "Doc"),
        ("Bus", "Bus"),
    ],
)
def test_singular(word: str, expected: str) -> None:
    assert singular(word) == expected


def test_a_heading_names_one_model_or_none() -> None:
    names = SubjectNames(["Issue", "Role", "Permission"], ["Notificationrule"])
    assert names.model_in("Issue links: architecture notes") == "Issue"
    assert names.model_in("Roles and permissions") == "Role"
    assert names.model_in("Roles and Permissions") is None
    assert names.model_in("Notificationrule") == "Notificationrule"
    assert names.model_in("GitHub setup") == "GitHub"
    assert names.model_in("Release rota") is None
