"""Reads a doc's HTML into blocks whose offsets point into its plain text (`Doccontent.html` → `plainText`).

Claims point at the plain text Mnemosyne indexed, but code marks, headings, table cells and task items are only
visible in the HTML. Each HTML text node is located in the plain text in order (the renderer writes them in the same
order, with only line breaks between blocks), which gives every block, cell and code span its plain-text offsets.
Bad markup is reported as diagnostics; nothing here raises on input.
"""

from dataclasses import dataclass, field
from html.parser import HTMLParser

from app.claims.document import Block, BlockKind, ClaimDiagnostic, CodeSpan, Document, Span, TableBlock, TextBlock

_BLOCK_TAGS = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th", "pre", "blockquote", "div"})
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_VOID_TAGS = frozenset({"br", "col", "img", "input", "hr", "wbr", "meta", "link", "source", "area", "base", "embed"})
_STRONG_TAGS = frozenset({"strong", "b"})

CellKey = tuple[int, int, int]  # table, row, column


@dataclass
class _Element:
    tag: str
    block: int | None = None
    cell: CellKey | None = None
    code: int | None = None
    skipped: bool = False  # a code block or an unchecked task item: what it says is not stated


@dataclass(frozen=True)
class _Node:
    text: str
    block: int | None
    tag: str  # the tag of the innermost block element
    cell: CellKey | None
    code: int | None
    strong: bool
    skipped: bool
    in_list_or_table: bool


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.nodes: list[_Node] = []
        self.tables: list[list[list[CellKey]]] = []
        self.diagnostics: list[ClaimDiagnostic] = []
        self._stack: list[_Element] = []
        self._table_stack: list[int] = []
        self._counter = 0

    def _next_id(self) -> int:
        self._counter += 1
        return self._counter

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID_TAGS:
            return
        element = _Element(tag)
        if tag == "table":
            self.tables.append([])
            self._table_stack.append(len(self.tables) - 1)
        elif tag == "tr" and self._table_stack:
            self.tables[self._table_stack[-1]].append([])
        elif tag in {"td", "th"} and self._table_stack and self.tables[self._table_stack[-1]]:
            table = self._table_stack[-1]
            row = self.tables[table][-1]
            element.cell = (table, len(self.tables[table]) - 1, len(row))
            row.append(element.cell)
        if tag in _BLOCK_TAGS:
            element.block = self._next_id()
        if tag == "code":
            element.code = self._next_id()
        attributes = dict(attrs)
        unchecked_task = attributes.get("data-type") == "taskItem" and attributes.get("data-checked", "false") in {
            "false"
        }
        element.skipped = tag == "pre" or unchecked_task
        self._stack.append(element)

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS:
            return
        if not any(element.tag == tag for element in self._stack):
            self.diagnostics.append(ClaimDiagnostic(f"unparsable HTML: </{tag}> closes no open element"))
            return
        while self._stack:
            element = self._stack.pop()
            if element.tag == "table" and self._table_stack:
                self._table_stack.pop()
            if element.tag == tag:
                return
            self.diagnostics.append(ClaimDiagnostic(f"unparsable HTML: <{element.tag}> is not closed before </{tag}>"))

    def handle_data(self, data: str) -> None:
        blocks = [element for element in self._stack if element.block is not None]
        cells = [element.cell for element in self._stack if element.cell is not None]
        codes = [element.code for element in self._stack if element.code is not None]
        self.nodes.append(
            _Node(
                text=data,
                block=blocks[-1].block if blocks else None,
                tag=blocks[-1].tag if blocks else "",
                cell=cells[-1] if cells else None,
                code=codes[-1] if codes else None,
                strong=any(element.tag in _STRONG_TAGS for element in self._stack),
                skipped=any(element.skipped for element in self._stack),
                in_list_or_table=any(element.tag in {"li", "table"} for element in self._stack),
            )
        )

    def finish(self) -> None:
        self.close()
        self.diagnostics.extend(
            ClaimDiagnostic(f"unparsable HTML: <{element.tag}> is never closed") for element in self._stack
        )


def _locate(text: str, plain: str, cursor: int) -> int | None:
    """Where `text` starts in `plain` at or after `cursor`: right after the line breaks between blocks, else the next
    occurrence; None when it is not there."""
    start = cursor
    while start < len(plain) and plain[start] == "\n":
        start += 1
    if plain.startswith(text, start):
        return start
    found = plain.find(text, cursor)
    return None if found < 0 else found


@dataclass
class _Group:
    """The located nodes of one block or one table cell."""

    nodes: list[tuple[_Node, Span]] = field(default_factory=list)

    @property
    def span(self) -> Span:
        return Span(self.nodes[0][1].start, self.nodes[-1][1].end)


def read_html(html: str, plain: str) -> Document:
    """The blocks of `html`, with offsets into `plain`, the plain text rendered from the same document."""
    parser = _Parser()
    parser.feed(html)
    parser.finish()
    diagnostics = list(parser.diagnostics)
    groups: dict[object, _Group] = {}
    order: list[object] = []
    cursor = 0
    for node in parser.nodes:
        if not node.text:
            continue
        start = _locate(node.text, plain, cursor)
        if start is None:
            if node.text.strip():
                diagnostics.append(
                    ClaimDiagnostic(f"unparsable HTML: text {node.text[:40]!r} is not in the plain text")
                )
            continue
        cursor = start + len(node.text)
        key: object = ("cell", node.cell) if node.cell is not None else ("block", node.block)
        order_key: object = ("table", node.cell[0]) if node.cell is not None else key
        if order_key not in order:
            order.append(order_key)
        groups.setdefault(key, _Group()).nodes.append((node, Span(start, cursor)))
    blocks = [_block(key, groups, parser.tables) for key in order]
    return Document(plain, tuple(block for block in blocks if block is not None), tuple(diagnostics))


def _block(key: object, groups: dict[object, _Group], tables: list[list[list[CellKey]]]) -> Block | None:
    if isinstance(key, tuple) and key[0] == "table":
        rows = tuple(
            tuple(groups[("cell", cell)].span if ("cell", cell) in groups else Span(0, 0) for cell in row)
            for row in tables[key[1]]
        )
        return TableBlock(rows)
    group = groups[key]
    first = group.nodes[0][0]
    if first.skipped:
        return None
    if first.tag in _HEADINGS:
        kind = BlockKind.HEADING
    elif first.tag == "p" and not first.in_list_or_table and all(node.strong for node, _ in group.nodes):
        kind = BlockKind.CAPTION
    else:
        kind = BlockKind.PROSE
    return TextBlock(kind, group.span, _code_spans(group))


def _code_spans(group: _Group) -> tuple[CodeSpan, ...]:
    spans: list[tuple[int, Span]] = []
    for node, span in group.nodes:
        if node.code is None:
            continue
        if spans and spans[-1][0] == node.code:
            spans[-1] = (node.code, Span(spans[-1][1].start, span.end))
        else:
            spans.append((node.code, span))
    return tuple(CodeSpan(span, span) for _, span in spans)
