"""SQL DDL parser: tables and columns from CREATE TABLE and ALTER TABLE ADD/DROP/RENAME COLUMN.

Facts reuse the v1 vocabulary (no SQL predicate was invented): a table is `model:<table>` with `table` and one
`has_field` per column; each column is `field:<table>.<column>` with `type`. A `has_field` value may also carry
`not_null`, `default` and `primary_key` when the column has them. Statements are applied in file order, so a column
added then dropped leaves no fact. Evidence is the line range of each statement that shaped the fact.

Indexes (CREATE [UNIQUE] INDEX) are recognised and skipped: the vocabulary has no predicate for them yet.
Statements this parser does not model (INSERT, UPDATE, functions, DO blocks) are skipped silently; a statement it
should model but cannot read, and a quote or comment that never closes, give a diagnostic.
"""

import re
from dataclasses import dataclass, field

from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError

from app.domain.facts import Evidence, Fact, JsonValue, Kind
from app.parsers.base import Diagnostic, Parser, ParseResult, SourceFile
from app.parsers.sql_statements import Statement, split_statements

_DIALECT = "postgres"
_ANSI = re.compile(chr(27) + r"\[[0-9;]*m")
_MODELLED = re.compile(r"(?i)^\s*(?:create\s+table\b|alter\s+table\b|create\s+(?:unique\s+)?index\b)")


@dataclass
class _Column:
    name: str
    type: str
    not_null: bool = False
    default: str | None = None
    primary_key: bool = False
    evidence: list[Evidence] = field(default_factory=list)


@dataclass
class _Table:
    name: str
    declared: bool
    evidence: list[Evidence] = field(default_factory=list)
    columns: dict[str, _Column] = field(default_factory=dict)


def _reason(error: Exception) -> str:
    """The first line of the parser's complaint, without its terminal colour codes."""
    lines = _ANSI.sub("", str(error)).splitlines()
    return lines[0].strip() if lines else "cannot read the statement"


def _column_from(definition: exp.ColumnDef, evidence: Evidence) -> _Column:
    kind = definition.args.get("kind")
    column = _Column(
        name=definition.name,
        type=kind.sql(dialect=_DIALECT).lower() if kind is not None else "unknown",
        evidence=[evidence],
    )
    for constraint in definition.args.get("constraints") or []:
        detail = constraint.args.get("kind")
        if isinstance(detail, exp.NotNullColumnConstraint):
            column.not_null = True
        elif isinstance(detail, exp.PrimaryKeyColumnConstraint):
            column.primary_key = True
        elif isinstance(detail, exp.DefaultColumnConstraint):
            column.default = detail.this.sql(dialect=_DIALECT)
    return column


def _has_field_value(column: _Column) -> dict[str, JsonValue]:
    value: dict[str, JsonValue] = {"field": column.name, "type": column.type}
    if column.not_null:
        value["not_null"] = True
    if column.default is not None:
        value["default"] = column.default
    if column.primary_key:
        value["primary_key"] = True
    return value


class _Schema:
    """The tables as the statements read so far leave them."""

    def __init__(self) -> None:
        self._tables: dict[str, _Table] = {}

    def create(self, statement: exp.Create, evidence: Evidence) -> None:
        schema = statement.this
        if not isinstance(schema, exp.Schema) or not isinstance(schema.this, exp.Table):
            return
        if statement.args.get("exists") and schema.this.name in self._tables:
            return  # CREATE TABLE IF NOT EXISTS on a table already created: a no-op
        table = _Table(name=schema.this.name, declared=True, evidence=[evidence])
        for item in schema.expressions:
            if isinstance(item, exp.ColumnDef):
                table.columns[item.name] = _column_from(item, evidence)
            elif isinstance(item, exp.PrimaryKey):
                for key in item.expressions:
                    if key.name in table.columns:
                        table.columns[key.name].primary_key = True
        self._tables[table.name] = table

    def alter(self, statement: exp.Alter, evidence: Evidence) -> None:
        target = statement.this
        if not isinstance(target, exp.Table) or statement.args.get("kind") != "TABLE":
            return
        table = self._tables.get(target.name)
        for action in statement.args.get("actions") or []:
            if isinstance(action, exp.ColumnDef):
                if table is None:  # the CREATE is in another file: the column is still a fact
                    table = self._tables.setdefault(target.name, _Table(name=target.name, declared=False))
                if action.name in table.columns and action.args.get("exists"):
                    continue
                table.columns[action.name] = _column_from(action, evidence)
            elif table is None:
                continue
            elif isinstance(action, exp.Drop) and action.args.get("kind") == "COLUMN":
                for dropped in action.args.get("tables") or []:
                    table.columns.pop(dropped.name, None)
            elif isinstance(action, exp.RenameColumn):
                old, new = action.this.name, action.args["to"].name
                if old in table.columns:
                    table.columns[old].name = new
                    table.columns[old].evidence.append(evidence)
                    table.columns = {(new if key == old else key): column for key, column in table.columns.items()}

    def facts(self) -> tuple[Fact, ...]:
        facts: list[Fact] = []
        for table in self._tables.values():
            subject = f"model:{table.name}"
            if table.declared:
                facts.append(Fact(subject, "table", {"table": table.name}, Kind.MODEL, tuple(table.evidence)))
            for column in table.columns.values():
                evidence = tuple(column.evidence)
                facts.append(Fact(subject, "has_field", _has_field_value(column), Kind.MODEL, evidence))
                facts.append(
                    Fact(f"field:{table.name}.{column.name}", "type", {"type": column.type}, Kind.FIELD, evidence)
                )
        return tuple(facts)


class SqlDdlParser(Parser):
    @property
    def name(self) -> str:
        return "sql-ddl"

    @property
    def path_globs(self) -> tuple[str, ...]:
        return ("db/manual/**/*.sql",)

    def parse(self, source: SourceFile) -> ParseResult:
        split = split_statements(source.text.removeprefix("﻿"))
        diagnostics: list[Diagnostic] = []
        schema = _Schema()
        for statement in split.statements:
            if _MODELLED.match(statement.text):
                self._apply(schema, statement, source, diagnostics)
        if split.problem is not None:
            diagnostics.append(Diagnostic(source.path, split.problem.line, split.problem.message))
        return ParseResult(schema.facts(), tuple(diagnostics))

    @staticmethod
    def _apply(schema: _Schema, statement: Statement, source: SourceFile, diagnostics: list[Diagnostic]) -> None:
        evidence = Evidence(source.repository, source.commit, source.path, statement.line_start, statement.line_end)
        try:
            parsed = parse_one(statement.text, read=_DIALECT)
        except (SqlglotError, RecursionError) as error:
            diagnostics.append(Diagnostic(source.path, statement.line_start, _reason(error)))
            return
        if isinstance(parsed, exp.Command):  # sqlglot's fallback for syntax it cannot read as ALTER/CREATE
            diagnostics.append(Diagnostic(source.path, statement.line_start, "cannot read the statement"))
        elif isinstance(parsed, exp.Create) and parsed.args.get("kind") == "TABLE":
            schema.create(parsed, evidence)
        elif isinstance(parsed, exp.Alter):
            schema.alter(parsed, evidence)
