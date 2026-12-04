import pytest

from app.domain.facts import Evidence, Fact, Kind
from app.parsers.base import Diagnostic, Parser, ParseResult, SourceFile


class TableParser(Parser):
    """A dummy parser: each `table: <name>` line of a model file is a `table` fact; any other line is malformed."""

    @property
    def name(self) -> str:
        return "dummy-table"

    @property
    def path_globs(self) -> tuple[str, ...]:
        return ("models/*.txt",)

    def parse(self, source: SourceFile) -> ParseResult:
        model = source.path.rsplit("/", 1)[-1].removesuffix(".txt")
        facts: list[Fact] = []
        diagnostics: list[Diagnostic] = []
        for number, line in enumerate(source.text.splitlines(), start=1):
            key, _, table = line.partition(": ")
            if key != "table" or not table:
                diagnostics.append(Diagnostic(path=source.path, line=number, message=f"cannot read {line!r}"))
                continue
            evidence = Evidence(
                repository=source.repository,
                commit=source.commit,
                path=source.path,
                line_start=number,
                line_end=number,
            )
            facts.append(
                Fact(
                    subject=f"model:{model}",
                    predicate="table",
                    value={"table": table},
                    kind=Kind.MODEL,
                    evidence=(evidence,),
                )
            )
        return ParseResult(facts=tuple(facts), diagnostics=tuple(diagnostics))


def source(text: str) -> SourceFile:
    return SourceFile(repository="repo-gaia", commit="9d2d788", path="models/Workspace.txt", text=text)


def test_a_parser_turns_a_file_into_facts_with_evidence() -> None:
    parser: Parser = TableParser()

    result = parser.parse(source("table: workspaces"))

    assert parser.name == "dummy-table"
    assert parser.path_globs == ("models/*.txt",)
    assert result.diagnostics == ()
    [fact] = result.facts
    assert fact.subject == "model:Workspace"
    assert fact.value == {"table": "workspaces"}
    assert fact.evidence == (
        Evidence(repository="repo-gaia", commit="9d2d788", path="models/Workspace.txt", line_start=1, line_end=1),
    )


def test_malformed_input_is_a_diagnostic_not_an_exception() -> None:
    result = TableParser().parse(source("table: workspaces\n<?php broken"))

    assert len(result.facts) == 1
    assert result.diagnostics == (
        Diagnostic(path="models/Workspace.txt", line=2, message="cannot read '<?php broken'"),
    )


def test_a_parse_result_defaults_to_nothing_found() -> None:
    assert ParseResult() == ParseResult(facts=(), diagnostics=())


def test_a_diagnostic_may_concern_the_whole_file_but_lines_are_one_based() -> None:
    assert Diagnostic(path="models/Workspace.txt", line=None, message="not UTF-8").line is None
    with pytest.raises(ValueError):
        Diagnostic(path="models/Workspace.txt", line=0, message="bad")


def test_a_parser_must_implement_the_interface() -> None:
    class Incomplete(Parser):
        pass

    with pytest.raises(TypeError):
        Incomplete()
