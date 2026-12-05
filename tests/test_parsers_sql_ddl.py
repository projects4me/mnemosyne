from pathlib import Path

import pytest

from app.domain.facts import Evidence
from app.parsers.base import ParseResult, SourceFile
from app.parsers.sql_ddl import SqlDdlParser
from app.parsers.sql_statements import split_statements
from tests.corpus_helpers import SOURCES, load_manifest

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sql"


def parse_text(text: str, path: str = "db/manual/x.sql") -> ParseResult:
    return SqlDdlParser().parse(SourceFile("gaia", "abc123", path, text))


def parse_fixture(name: str) -> ParseResult:
    return parse_text((FIXTURES / name).read_text(encoding="utf-8"), f"db/manual/{name}")


def test_names_and_globs() -> None:
    parser = SqlDdlParser()
    assert parser.name == "sql-ddl"
    assert parser.path_globs == ("db/manual/**/*.sql",)


def test_corpus_sql_file_is_dml_only_and_gives_no_facts_and_no_diagnostics() -> None:
    commit, _ = load_manifest()
    text = (SOURCES / "db/manual/workspaces_default.sql").read_text(encoding="utf-8")
    result = SqlDdlParser().parse(SourceFile("gaia", commit, "db/manual/workspaces_default.sql", text))
    assert result == ParseResult()


def test_create_table_gives_table_fields_and_types_with_statement_evidence() -> None:
    result = parse_text(
        'CREATE TABLE IF NOT EXISTS public."workItems" (\n'
        "    id varchar(36) NOT NULL,\n"
        '    "dateCreated" timestamp DEFAULT now(),\n'
        "    price numeric(10, 2),\n"
        "    PRIMARY KEY (id)\n"
        ");\n"
    )
    assert result.diagnostics == ()
    evidence = (Evidence("gaia", "abc123", "db/manual/x.sql", 1, 6),)
    assert [(f.subject, f.predicate, f.value) for f in result.facts] == [
        ("model:workItems", "table", {"table": "workItems"}),
        ("model:workItems", "has_field", {"field": "id", "type": "varchar(36)", "not_null": True, "primary_key": True}),
        ("field:workItems.id", "type", {"type": "varchar(36)"}),
        ("model:workItems", "has_field", {"field": "dateCreated", "type": "timestamp", "default": "CURRENT_TIMESTAMP"}),
        ("field:workItems.dateCreated", "type", {"type": "timestamp"}),
        ("model:workItems", "has_field", {"field": "price", "type": "decimal(10, 2)"}),
        ("field:workItems.price", "type", {"type": "decimal(10, 2)"}),
    ]
    assert all(f.evidence == evidence for f in result.facts)


def test_alter_statements_apply_in_order_and_dml_and_indexes_are_skipped() -> None:
    result = parse_fixture("mixed_ddl_dml.sql")
    values = {(f.subject, f.predicate): f.value for f in result.facts}
    assert ("model:workItems", "table") in values
    fields = [f.value["field"] for f in result.facts if f.predicate == "has_field" and f.subject == "model:workItems"]  # type: ignore[index]
    assert fields == ["id", "cost", "ownerId"]
    assert ("field:workItems.cost", "type") in values
    assert ("field:workItems.price", "type") not in values
    assert ("field:workItems.dateCreated", "type") not in values
    # a column added to a table created elsewhere is still a fact, without a table fact
    assert ("model:elsewhere", "table") not in values
    assert values[("model:elsewhere", "has_field")] == {"field": "note", "type": "text"}
    # the renamed column keeps the evidence of the CREATE and of the RENAME
    cost = next(f for f in result.facts if f.subject == "field:workItems.cost")
    assert [(e.line_start, e.line_end) for e in cost.evidence] == [(2, 7), (10, 10)]
    # only the broken statement is reported
    assert [(d.line, d.path) for d in result.diagnostics] == [(14, "db/manual/mixed_ddl_dml.sql")]


def test_unterminated_string_gives_a_diagnostic_and_keeps_earlier_facts() -> None:
    result = parse_fixture("unterminated_string.sql")
    assert [f.subject for f in result.facts] == ["model:ok_before", "model:ok_before", "field:ok_before.id"]
    assert [(d.line, d.message) for d in result.diagnostics] == [(2, "unterminated string")]


def test_unterminated_identifier_and_block_comment_give_diagnostics() -> None:
    identifier = parse_fixture("unterminated_identifier.sql")
    assert identifier.facts == ()
    assert [(d.line, d.message) for d in identifier.diagnostics] == [(1, "unterminated quoted identifier")]
    block = parse_fixture("ddl_comment_and_unterminated_block.sql")
    assert next(f.subject for f in block.facts) == "model:a"
    assert [(d.line, d.message) for d in block.diagnostics] == [(2, "unterminated block comment")]


def test_dollar_quoted_body_does_not_split_and_hides_its_ddl() -> None:
    result = parse_fixture("dollar_quotes.sql")
    assert result.diagnostics == ()
    tables = [f.value["table"] for f in result.facts if f.predicate == "table"]  # type: ignore[index]
    assert tables == ["after_body"]
    assert result.facts[0].evidence[0].line_start == 9


def test_unterminated_dollar_quote_gives_a_diagnostic() -> None:
    result = parse_text("CREATE TABLE a (id int);\nDO $x$ BEGIN\n")
    assert [(d.line, d.message) for d in result.diagnostics] == [(2, "unterminated dollar-quoted body $x$")]
    assert len(result.facts) == 3


def test_comment_only_file_has_no_facts_and_no_diagnostics() -> None:
    assert parse_fixture("comment_only.sql") == ParseResult()


def test_empty_file_and_stray_semicolons() -> None:
    assert parse_text("") == ParseResult()
    assert parse_text(";;\n;") == ParseResult()


def test_quotes_comments_and_doubled_quotes_do_not_split() -> None:
    text = "CREATE TABLE a ( -- c; d\n  \"we;ird\" text DEFAULT 'it''s;', /* ; */ b int\n);"
    result = parse_text(text)
    assert result.diagnostics == ()
    fields = [f.value["field"] for f in result.facts if f.predicate == "has_field"]  # type: ignore[index]
    assert fields == ["we;ird", "b"]


def test_nested_block_comment_and_statement_without_final_semicolon() -> None:
    split = split_statements("/* a /* b */ c */ SELECT 1")
    assert [(s.text, s.line_start, s.line_end) for s in split.statements] == [("SELECT 1", 1, 1)]


def test_alter_edge_cases_are_ignored_quietly() -> None:
    result = parse_text(
        "CREATE TABLE a (id int, x int);\n"
        "ALTER TABLE ghost DROP COLUMN x;\n"
        "ALTER TABLE ghost RENAME COLUMN x TO y;\n"
        "ALTER TABLE a RENAME COLUMN nope TO y;\n"
        "ALTER TABLE a DROP COLUMN nope;\n"
        "ALTER TABLE a ADD CONSTRAINT c UNIQUE (id);\n"
        "ALTER INDEX i RENAME TO j;\n"
        "CREATE TABLE b AS SELECT 1;\n"
        "CREATE TABLE c (x, PRIMARY KEY (missing), y);\n"
        "CREATE TABLE d (id int, PRIMARY KEY (id));\n"
    )
    assert result.diagnostics == ()
    subjects = {f.subject for f in result.facts}
    assert "model:ghost" not in subjects
    assert {"model:a", "field:a.id", "field:a.x", "model:d"} <= subjects


@pytest.mark.parametrize("sql", ["CREATE TABLE a (", "ALTER TABLE a ADD COLUMN", "CREATE TABLE a (id int,;"])
def test_unreadable_statement_gives_a_clean_one_line_diagnostic(sql: str) -> None:
    result = parse_text("\n" + sql)
    assert result.facts == ()
    assert len(result.diagnostics) == 1
    assert result.diagnostics[0].line == 2
    assert "\n" not in result.diagnostics[0].message and "\x1b" not in result.diagnostics[0].message


def test_repeated_create_if_not_exists_keeps_earlier_alter_columns() -> None:
    result = parse_text(
        "CREATE TABLE t (a int);\n"
        "ALTER TABLE t ADD COLUMN b int;\n"
        "CREATE TABLE IF NOT EXISTS t (a int);\n"
        "ALTER TABLE t ADD COLUMN IF NOT EXISTS b text;\n"
    )
    types = {f.subject: f.value for f in result.facts if f.predicate == "type"}
    assert types == {"field:t.a": {"type": "int"}, "field:t.b": {"type": "int"}}


def test_leading_bom_does_not_hide_first_statement() -> None:
    result = parse_text("\ufeffCREATE TABLE t (a int);")
    assert any(f.subject == "model:t" and f.predicate == "table" for f in result.facts)


def test_dollar_inside_identifier_is_not_a_dollar_quote() -> None:
    split = split_statements("SELECT my$tbl$x; SELECT 2;")
    assert split.problem is None
    assert len(split.statements) == 2
