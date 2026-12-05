"""The decision record parser against the frozen corpus and the malformed fixtures in tests/fixtures/adr."""

from pathlib import Path

import pytest

from app.domain.facts import Fact
from app.parsers.base import SourceFile
from app.parsers.decision_records import DecisionRecordParser, read_records
from tests.corpus_helpers import EXPECTED, SOURCES, load_facts, load_manifest

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "adr"
COMMIT, _ = load_manifest()
PARSER = DecisionRecordParser()
# Gaia rbac has D-066 twice: the issue wants a diagnostic for a repeated id, and the real file has one.
KNOWN_DIAGNOSTICS = {"docs/architecture/rbac/decisions.md": ["D-066: id repeated in this file"]}


def parse_fixture(name: str) -> tuple[list[Fact], list[str]]:
    text = (FIXTURES / name).read_text(encoding="utf-8")
    result = PARSER.parse(SourceFile("fixtures", "c0ffee", f"adr/{name}", text))
    return list(result.facts), [f"{d.line}:{d.message}" for d in result.diagnostics]


def test_corpus_records_match_the_hand_checked_facts() -> None:
    expected = load_facts(EXPECTED / "decisions.json")
    found: list[Fact] = []
    for path in sorted({fact.evidence[0].path for fact in expected}):
        text = (SOURCES / path).read_text(encoding="utf-8")
        result = PARSER.parse(SourceFile("gaia", COMMIT, path, text))
        assert [d.message for d in result.diagnostics] == KNOWN_DIAGNOSTICS.get(path, [])
        found.extend(result.facts)
    wanted = {(f.subject, f.predicate) for f in expected}
    picked = [f for f in found if (f.subject, f.predicate) in wanted]
    assert len(picked) == 20
    assert sorted(picked, key=lambda f: (f.subject, f.predicate)) == sorted(
        expected, key=lambda f: (f.subject, f.predicate)
    )


def test_name_and_globs() -> None:
    assert PARSER.name == "decision_records"
    assert PARSER.path_globs == ("docs/architecture/**/decisions.md",)


def test_heading_without_table_gives_a_diagnostic_and_keeps_other_records() -> None:
    facts, diagnostics = parse_fixture("heading_without_table.md")
    assert diagnostics == ["3:D-001: heading without a table"]
    assert {f.subject.rsplit("#", 1)[1] for f in facts} == {"D-002"}


def test_table_without_status() -> None:
    facts, diagnostics = parse_fixture("table_without_status.md")
    assert facts == []
    assert diagnostics == ["1:D-001: table without a Status row"]


def test_broken_rows() -> None:
    facts, diagnostics = parse_fixture("broken_row.md")
    assert facts == []
    assert diagnostics == [
        "1:D-001: table without a Status row",
        "5:D-001: malformed table row",
        "7:D-001: malformed table row",
    ]


def test_duplicate_id_gives_two_records_and_a_diagnostic() -> None:
    facts, diagnostics = parse_fixture("duplicate_id.md")
    assert diagnostics == ["7:D-001: id repeated in this file"]
    statuses = [f.value for f in facts if f.predicate == "status"]
    assert statuses == [{"status": "Accepted"}, {"status": "Superseded by D-005"}]
    assert [f.evidence[0].line_start for f in facts if f.predicate == "title"] == [1, 7]


def test_empty_file() -> None:
    facts, diagnostics = parse_fixture("empty.md")
    assert facts == []
    assert diagnostics == ["None:no decision records found"]


def test_rows_and_mentioned_identifiers() -> None:
    text = (FIXTURES / "heading_without_table.md").read_text(encoding="utf-8")
    records, _ = read_records("x.md", text)
    record = records[1]
    assert (record.rationale, record.implications) == ("Because.", "None.")
    assert record.mentions == ("Foo", "Bar")
    assert records[0].mentions == ()


def test_escaped_pipe_bare_pipe_and_empty_status() -> None:
    text = (
        "### D-001 — T\n\n| | |\n|---|---|\n| Status | a \\| b |\n| Decision | `x | y` |\n\n"
        "### D-002 — U\n\n| Status |  |\n| Status | x |\n"
    )
    records, diagnostics = read_records("x.md", text)
    assert records[0].status == "a | b"
    assert records[0].mentions == ("x | y",)
    assert [d.message for d in diagnostics] == ["D-002: empty Status", "D-002: repeated Status row ignored"]
    facts = PARSER.parse(SourceFile("r", "c", "x.md", text)).facts
    assert {f.subject for f in facts} == {"decision:x.md#D-001"}


@pytest.mark.parametrize("line", ["|", "| a | b \\|", "| only |"])
def test_unclosed_rows_are_reported(line: str) -> None:
    _, diagnostics = read_records("x.md", "### D-001 — T\n\n" + line + "\n")
    assert any("malformed" in d.message for d in diagnostics)
