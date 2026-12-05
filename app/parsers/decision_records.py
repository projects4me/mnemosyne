"""Decision records in `docs/architecture/**/decisions.md`: what was decided, its status and where.

A record is a `### D-NNN — title` heading (em dash or hyphen) followed by a two-column table whose rows are
`Status`, `Decision`, `Rationale` and `Implications`. Each record gives a `title` and a `status` fact whose evidence is
the heading through the `Status` row. A status such as "Accepted; consequence settled by D-009" is kept as written.

The v1 vocabulary has no predicate for the other rows, so they are not facts: `read_records` returns them (with the
code spans of the Decision text as mentioned identifiers) for a later issue to give a predicate.
"""

import re
from dataclasses import dataclass

from app.domain.facts import Evidence, Fact, Kind
from app.parsers.base import Diagnostic, Parser, ParseResult, SourceFile

HEADING = re.compile(r"^###\s+(D-\d+)\s+[—-]\s+(.*?)\s*$")
ANY_HEADING = re.compile(r"^#{1,3}\s")
CODE_SPAN = re.compile(r"`([^`]+)`")
ROW_LABELS = {"status": "status", "decision": "decision", "rationale": "rationale", "implications": "implications"}


@dataclass(frozen=True)
class DecisionRecord:
    """One record as read from the file; `line_end` is the Status row, or the heading when there is none."""

    record_id: str
    title: str
    line_start: int
    line_end: int
    status: str | None
    decision: str | None
    rationale: str | None
    implications: str | None

    @property
    def mentions(self) -> tuple[str, ...]:
        """Code spans of the Decision text, in order of first appearance."""
        return tuple(dict.fromkeys(CODE_SPAN.findall(self.decision or "")))


def _split_row(line: str) -> tuple[str, str] | None:
    """The label and value of a `| label | value |` row, or None when it is not closed or has no value cell.

    The value is everything after the label cell: real records hold a bare `|` in code spans (an `a | b` list of
    states), which a stricter reading of the table would call a third column.
    """
    text = line.strip()
    if len(text) < 2 or not text.startswith("|") or not text.endswith("|") or text.endswith(r"\|"):
        return None
    parts = re.split(r"(?<!\\)\|", text[1:-1], maxsplit=1)
    if len(parts) != 2:
        return None
    return parts[0].strip(), parts[1].strip().replace(r"\|", "|")


def _read_record(
    path: str, heading_line: int, match: re.Match[str], block: list[str], diagnostics: list[Diagnostic]
) -> DecisionRecord:
    record_id = match.group(1)
    rows: dict[str, tuple[int, str]] = {}
    saw_table = False
    for offset, line in enumerate(block, start=heading_line + 1):
        if not line.lstrip().startswith("|"):
            continue
        saw_table = True
        row = _split_row(line)
        if row is None:
            diagnostics.append(Diagnostic(path, offset, f"{record_id}: malformed table row"))
            continue
        label, value = row
        key = ROW_LABELS.get(label.lower())
        if key is None:
            continue
        if key in rows:
            diagnostics.append(Diagnostic(path, offset, f"{record_id}: repeated {label} row ignored"))
            continue
        rows[key] = (offset, value)
    if not saw_table:
        diagnostics.append(Diagnostic(path, heading_line, f"{record_id}: heading without a table"))
    elif "status" not in rows:
        diagnostics.append(Diagnostic(path, heading_line, f"{record_id}: table without a Status row"))
    elif not rows["status"][1]:
        diagnostics.append(Diagnostic(path, rows["status"][0], f"{record_id}: empty Status"))

    def value_of(key: str) -> str | None:
        return rows[key][1] if key in rows else None

    status_line = rows["status"][0] if "status" in rows else heading_line
    return DecisionRecord(
        record_id=record_id,
        title=match.group(2),
        line_start=heading_line,
        line_end=status_line,
        status=value_of("status"),
        decision=value_of("decision"),
        rationale=value_of("rationale"),
        implications=value_of("implications"),
    )


def read_records(path: str, text: str) -> tuple[tuple[DecisionRecord, ...], tuple[Diagnostic, ...]]:
    """Every record of one file in file order, and the problems found (never raises)."""
    lines = text.splitlines()
    diagnostics: list[Diagnostic] = []
    starts = [(index + 1, match) for index, line in enumerate(lines) if (match := HEADING.match(line))]
    headings = [index + 1 for index, line in enumerate(lines) if ANY_HEADING.match(line)]
    records: list[DecisionRecord] = []
    seen: set[str] = set()
    for line_number, match in starts:
        end = next((number for number in headings if number > line_number), len(lines) + 1)
        record = _read_record(path, line_number, match, lines[line_number : end - 1], diagnostics)
        if record.record_id in seen:
            diagnostics.append(Diagnostic(path, line_number, f"{record.record_id}: id repeated in this file"))
        seen.add(record.record_id)
        records.append(record)
    if not records:
        diagnostics.append(Diagnostic(path, None, "no decision records found"))
    return tuple(records), tuple(sorted(diagnostics, key=lambda item: (item.line or 0, item.message)))


class DecisionRecordParser(Parser):
    @property
    def name(self) -> str:
        return "decision_records"

    @property
    def path_globs(self) -> tuple[str, ...]:
        return ("docs/architecture/**/decisions.md",)

    def parse(self, source: SourceFile) -> ParseResult:
        records, diagnostics = read_records(source.path, source.text)
        facts: list[Fact] = []
        for record in records:
            if record.status is None or not record.status:
                continue
            evidence = (Evidence(source.repository, source.commit, source.path, record.line_start, record.line_end),)
            subject = f"decision:{source.path}#{record.record_id}"
            facts.append(Fact(subject, "title", {"title": record.title}, Kind.DECISION, evidence))
            facts.append(Fact(subject, "status", {"status": record.status}, Kind.DECISION, evidence))
        return ParseResult(tuple(facts), diagnostics)
