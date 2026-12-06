"""Reads markdown (decision records) and plain record text into blocks, line by line.

Each line is its own block, so a sentence never runs across a line break: headings (`#`), a bold caption line
(`**Timelog fields**`), pipe tables with their delimiter row, list items (an unchecked task item `- [ ]` states a
to-do and is left out) and the rest as prose. Fenced code blocks are left out. Inline code spans are backtick runs
closed by a run of the same length, as in CommonMark.
"""

import re
from itertools import pairwise

from app.claims.document import Block, BlockKind, CodeSpan, Document, Span, TableBlock, TextBlock

_HEADING = re.compile(r"#{1,6}[ \t]+")
_CAPTION = re.compile(r"\*\*[^*\n]+\*\*:?[ \t]*")
_LIST_ITEM = re.compile(r"[ \t]*(?:[-*+]|\d+[.)])[ \t]+(?P<task>\[(?P<mark>[ xX])\](?:[ \t]+|$))?")
_FENCE = re.compile(r"[ \t]*(```|~~~)")
_DELIMITER_ROW = re.compile(r"[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*")
_BACKTICKS = re.compile(r"`+")


def read_markdown(text: str) -> Document:
    lines = _lines(text)
    blocks: list[Block] = []
    index = 0
    in_fence = False
    while index < len(lines):
        start, end = lines[index]
        line = text[start:end]
        if _FENCE.match(line):
            in_fence = not in_fence
        elif in_fence or not line.strip():
            pass
        elif _is_table_start(text, lines, index):
            table_end = index + 2
            while table_end < len(lines) and text[lines[table_end][0] : lines[table_end][1]].lstrip().startswith("|"):
                table_end += 1
            rows = [lines[index], *lines[index + 2 : table_end]]
            blocks.append(TableBlock(tuple(_cells(text, row_start, row_end) for row_start, row_end in rows)))
            index = table_end
            continue
        else:
            block = _text_block(text, start, end)
            if block is not None:
                blocks.append(block)
        index += 1
    return Document(text, tuple(blocks))


def _lines(text: str) -> list[tuple[int, int]]:
    lines: list[tuple[int, int]] = []
    start = 0
    for match in re.finditer(r"\r?\n", text):
        lines.append((start, match.start()))
        start = match.end()
    lines.append((start, len(text)))
    return lines


def _is_table_start(text: str, lines: list[tuple[int, int]], index: int) -> bool:
    if index + 1 >= len(lines):
        return False
    header = text[lines[index][0] : lines[index][1]]
    delimiter = text[lines[index + 1][0] : lines[index + 1][1]]
    return "|" in header and "|" in delimiter and _DELIMITER_ROW.fullmatch(delimiter) is not None


def _cells(text: str, start: int, end: int) -> tuple[Span, ...]:
    """The trimmed cells of a table row; a pipe inside a code span does not split a cell."""
    pipes = [position for position in range(start, end) if text[position] == "|"]
    inside_code = {
        position for span in _code_spans(text, start, end) for position in range(span.outer.start, span.outer.end)
    }
    bounds = [start - 1, *(p for p in pipes if p not in inside_code), end]
    cells: list[Span] = []
    for left, right in pairwise(bounds):
        cell_start, cell_end = left + 1, right
        while cell_start < cell_end and text[cell_start].isspace():
            cell_start += 1
        while cell_end > cell_start and text[cell_end - 1].isspace():
            cell_end -= 1
        cells.append(Span(cell_start, cell_end))
    if cells and text[start:end].lstrip().startswith("|"):
        cells = cells[1:]
    if cells and text[start:end].rstrip().endswith("|"):
        cells = cells[:-1]
    return tuple(cells)


def _text_block(text: str, start: int, end: int) -> TextBlock | None:
    line = text[start:end]
    heading = _HEADING.match(line)
    if heading:
        return TextBlock(BlockKind.HEADING, Span(start + heading.end(), end), _code_spans(text, start, end))
    if _CAPTION.fullmatch(line):
        return TextBlock(BlockKind.CAPTION, Span(start, end))
    item = _LIST_ITEM.match(line)
    if item:
        if item.group("task") and item.group("mark") == " ":
            return None
        start += item.end()
    while start < end and text[start].isspace():
        start += 1
    return TextBlock(BlockKind.PROSE, Span(start, end), _code_spans(text, start, end)) if start < end else None


def _code_spans(text: str, start: int, end: int) -> tuple[CodeSpan, ...]:
    spans: list[CodeSpan] = []
    position = start
    while True:
        opening = _BACKTICKS.search(text, position, end)
        if opening is None:
            return tuple(spans)
        closing = _BACKTICKS.search(text, opening.end(), end)
        while closing is not None and len(closing.group(0)) != len(opening.group(0)):
            closing = _BACKTICKS.search(text, closing.end(), end)
        if closing is None:
            position = opening.end()
            continue
        inner_start, inner_end = opening.end(), closing.start()
        if inner_end - inner_start >= 2 and text[inner_start] == " " and text[inner_end - 1] == " ":
            inner_start, inner_end = inner_start + 1, inner_end - 1
        if inner_end > inner_start:
            spans.append(CodeSpan(Span(opening.start(), closing.end()), Span(inner_start, inner_end)))
        position = closing.end()
