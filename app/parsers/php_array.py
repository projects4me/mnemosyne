"""Reads the PHP literal subset of Gaia's metadata files without running PHP.

The subset: `array(...)` and `[...]` (keyed or not, nested, trailing commas), strings in single and double quotes
with their escapes, integers and floats, `true`/`false`/`null`, comments and top-level assignments such as
`$models['Vote'] = array(...);`. Any other expression (a constant, a concatenation, a call, a closure, an
interpolated string) becomes a `PhpOpaque` value with a diagnostic. Bad input never raises: what could not be read
is a `PhpDiagnostic` and the reader keeps going with what it has. Every value keeps its 1-based line range.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from typing import TypeAlias


@dataclass(frozen=True)
class PhpDiagnostic:
    """Why part of the source could not be read; `line` is 1-based."""

    line: int
    message: str


@dataclass(frozen=True)
class PhpScalar:
    value: str | int | float | bool | None
    line_start: int
    line_end: int


@dataclass(frozen=True)
class PhpOpaque:
    """An expression outside the literal subset, kept as its source text."""

    source: str
    line_start: int
    line_end: int


@dataclass(frozen=True)
class PhpEntry:
    """One array element; `key` is None for an unkeyed element. Lines run from the key to the end of the value."""

    key: "PhpValue | None"
    value: "PhpValue"
    line_start: int
    line_end: int


@dataclass(frozen=True)
class PhpArray:
    entries: tuple[PhpEntry, ...]
    line_start: int
    line_end: int

    def keyed(self) -> Iterator[tuple[str | int | float | bool | None, PhpEntry]]:
        """The entries that have a scalar key, with that key, in source order."""
        for entry in self.entries:
            if isinstance(entry.key, PhpScalar):
                yield entry.key.value, entry

    def entry(self, key: str) -> PhpEntry | None:
        """The last entry with this key (PHP keeps the last of duplicate keys)."""
        found = None
        for name, entry in self.keyed():
            if name == key:
                found = entry
        return found

    def get(self, key: str) -> "PhpValue | None":
        found = self.entry(key)
        return None if found is None else found.value


PhpValue: TypeAlias = PhpScalar | PhpArray | PhpOpaque


@dataclass(frozen=True)
class PhpAssignment:
    """A top-level `$variable[key]... = value;` statement."""

    variable: str
    keys: tuple[PhpValue, ...]
    value: PhpValue
    line_start: int
    line_end: int


@dataclass(frozen=True)
class PhpFile:
    assignments: tuple[PhpAssignment, ...]
    diagnostics: tuple[PhpDiagnostic, ...]


class TokenType(Enum):
    STRING = "string"
    NUMBER = "number"
    NAME = "name"
    VARIABLE = "variable"
    PUNCT = "punct"
    TEMPLATE = "template"  # a double-quoted string with interpolation: not a literal


@dataclass(frozen=True)
class Token:
    type: TokenType
    text: str
    value: str | int | float | None
    line: int
    end_line: int


_OPERATORS = (
    "<<<",
    "===",
    "!==",
    "**=",
    "??=",
    "...",
    "<=>",
    "=>",
    "->",
    "::",
    "==",
    "!=",
    "<=",
    ">=",
    ".=",
    "+=",
    "-=",
    "*=",
    "/=",
    "??",
    "&&",
    "||",
    "++",
    "--",
)
_NUMBER = re.compile(
    r"0[xX][0-9a-fA-F]+(?:_[0-9a-fA-F]+)*"
    r"|0[bB][01]+(?:_[01]+)*"
    r"|0[oO][0-7]+(?:_[0-7]+)*"
    r"|(?:\d+(?:_\d+)*)?\.\d+(?:_\d+)*(?:[eE][+-]?\d+)?"
    r"|\d+(?:_\d+)*(?:\.(?:\d+(?:_\d+)*)?)?(?:[eE][+-]?\d+)?"
)
_LABEL = r"[A-Za-z_\x80-\U0010ffff][\w\x80-\U0010ffff]*"
_NAME = re.compile(rf"\\?{_LABEL}(?:\\{_LABEL})*")
_VARIABLE = re.compile(rf"\${_LABEL}")
_OPEN_TAG = re.compile(r"<\?(?:php\b|=)?", re.IGNORECASE)
_DOUBLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "v": "\v", "e": "\x1b", "f": "\f", "\\": "\\", "$": "$", '"': '"'}
_OCTAL_ESCAPE = re.compile(r"[0-7]{1,3}")
_HEX_ESCAPE = re.compile(r"x[0-9a-fA-F]{1,2}")
_UNICODE_ESCAPE = re.compile(r"u\{([0-9a-fA-F]+)\}")


def _number_value(text: str) -> int | float:
    digits = text.replace("_", "")
    prefix = digits[:2].lower()
    if prefix == "0x":
        return int(digits[2:], 16)
    if prefix == "0b":
        return int(digits[2:], 2)
    if prefix == "0o":
        return int(digits[2:], 8)
    if any(char in digits for char in ".eE"):
        return float(digits)
    if len(digits) > 1 and digits.startswith("0") and all(char in "01234567" for char in digits):
        return int(digits, 8)  # PHP's legacy octal literal
    try:
        return int(digits)
    except ValueError:  # longer than Python's int-string limit; PHP overflows to float too
        return float(digits)


def _single_quoted(body: str) -> str:
    return re.sub(r"\\([\\'])", r"\1", body)


def _double_quoted(body: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(body):
        char = body[index]
        if char != "\\" or index + 1 == len(body):
            out.append(char)
            index += 1
            continue
        rest = body[index + 1 :]
        if rest[0] in _DOUBLE_ESCAPES:
            out.append(_DOUBLE_ESCAPES[rest[0]])
            index += 2
        elif match := _OCTAL_ESCAPE.match(rest):
            out.append(chr(int(match.group(), 8) & 0xFF))
            index += 1 + match.end()
        elif match := _HEX_ESCAPE.match(rest):
            out.append(chr(int(match.group()[1:], 16)))
            index += 1 + match.end()
        elif (match := _UNICODE_ESCAPE.match(rest)) and int(match.group(1), 16) <= 0x10FFFF:
            out.append(chr(int(match.group(1), 16)))
            index += 1 + match.end()
        else:
            out.append(char)
            index += 1
    return "".join(out)


class _Lexer:
    """Turns PHP source into tokens; text outside `<?php ... ?>` is skipped."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.line = 1
        self.tokens: list[Token] = []
        self.diagnostics: list[PhpDiagnostic] = []

    def run(self) -> None:
        if not self._skip_inline_html():
            self.diagnostics.append(PhpDiagnostic(1, "no '<?php' open tag: nothing to read"))
            return
        while self.pos < len(self.text):
            if not self._step():
                return

    def _advance_to(self, end: int) -> None:
        self.line += self.text.count("\n", self.pos, end)
        self.pos = end

    def _skip_inline_html(self) -> bool:
        match = _OPEN_TAG.search(self.text, self.pos)
        if match is None:
            self._advance_to(len(self.text))
            return False
        self._advance_to(match.end())
        return True

    def _add(self, kind: TokenType, end: int, value: str | int | float | None = None) -> None:
        start_line = self.line
        text = self.text[self.pos : end]
        self._advance_to(end)
        self.tokens.append(Token(kind, text, value, start_line, self.line))

    def _step(self) -> bool:
        """Read one token or skip one gap; False when the rest of the source cannot be read."""
        text, pos = self.text, self.pos
        char = text[pos]
        if char.isspace():
            end = pos + 1
            while end < len(text) and text[end].isspace():
                end += 1
            self._advance_to(end)
        elif text.startswith("?>", pos):
            self._advance_to(pos + 2)
            self._skip_inline_html()
        elif char == "#" or text.startswith("//", pos):
            end = len(text)
            for stop in ("\n", "?>"):
                found = text.find(stop, pos)
                if found != -1:
                    end = min(end, found)
            self._advance_to(end)
        elif text.startswith("/*", pos):
            end = text.find("*/", pos + 2)
            if end == -1:
                return self._fail("unterminated comment")
            self._advance_to(end + 2)
        elif char in "'\"":
            return self._string(char)
        elif match := _NUMBER.match(text, pos):
            self._add(TokenType.NUMBER, match.end(), _number_value(match.group()))
        elif match := _VARIABLE.match(text, pos):
            self._add(TokenType.VARIABLE, match.end(), match.group()[1:])
        elif match := _NAME.match(text, pos):
            self._add(TokenType.NAME, match.end(), match.group())
        else:
            operator = next((op for op in _OPERATORS if text.startswith(op, pos)), char)
            self._add(TokenType.PUNCT, pos + len(operator), operator)
        return True

    def _string(self, quote: str) -> bool:
        text = self.text
        index = self.pos + 1
        interpolated = False
        while index < len(text) and text[index] != quote:
            if text[index] == "\\":
                index += 1
            elif quote == '"' and (text.startswith("{$", index) or _VARIABLE.match(text, index)):
                interpolated = True
            index += 1
        if index >= len(text):
            return self._fail("unterminated string")
        body = text[self.pos + 1 : index]
        if quote == "'":
            self._add(TokenType.STRING, index + 1, _single_quoted(body))
        elif interpolated:
            self._add(TokenType.TEMPLATE, index + 1)
        else:
            self._add(TokenType.STRING, index + 1, _double_quoted(body))
        return True

    def _fail(self, message: str) -> bool:
        self.diagnostics.append(PhpDiagnostic(self.line, f"{message} from here to the end of the file"))
        return False


def tokenize(text: str) -> tuple[list[Token], list[PhpDiagnostic]]:
    lexer = _Lexer(text)
    lexer.run()
    return lexer.tokens, lexer.diagnostics


_OPENERS = {"(": ")", "[": "]", "{": "}"}
_CLOSERS = frozenset(_OPENERS.values())
_STOPS = frozenset({",", ";", "=>"}) | _CLOSERS
_OPAQUE_PREVIEW = 60
_MAX_DEPTH = 64  # deeper arrays are kept opaque instead of recursing further


class _Parser:
    def __init__(self, tokens: list[Token], diagnostics: list[PhpDiagnostic]) -> None:
        self.tokens = tokens
        self.index = 0
        self.diagnostics = diagnostics
        self.last_line = tokens[-1].end_line if tokens else 1
        self.depth = 0

    def _peek(self, ahead: int = 0) -> Token | None:
        index = self.index + ahead
        return self.tokens[index] if index < len(self.tokens) else None

    def _is(self, token: Token | None, *punct: str) -> bool:
        return token is not None and token.type is TokenType.PUNCT and token.text in punct

    def _note(self, line: int, message: str) -> None:
        self.diagnostics.append(PhpDiagnostic(line, message))

    def file(self) -> tuple[PhpAssignment, ...]:
        assignments: list[PhpAssignment] = []
        while (token := self._peek()) is not None:
            if token.type is TokenType.VARIABLE:
                assignment = self._assignment()
                if assignment is not None:
                    assignments.append(assignment)
            else:
                self._skip_statement()
        return tuple(assignments)

    def _assignment(self) -> PhpAssignment | None:
        start = self.tokens[self.index]
        self.index += 1
        keys: list[PhpValue] = []
        while self._is(self._peek(), "["):
            bracket = self.tokens[self.index]
            self.index += 1
            keys.append(self._expression())
            if not self._is(self._peek(), "]"):
                self._note(bracket.line, "'[' of a variable index is not closed")
                self._skip_statement()
                return None
            self.index += 1
        if not (self._is(self._peek(), "=") and keys):
            self._skip_statement()
            return None
        self.index += 1
        value = self._expression()
        end = self._peek()
        if self._is(end, ";"):
            self.index += 1
        else:
            found = "the end of the file" if end is None else repr(end.text)
            self._note(start.line, f"expected ';' after the assignment on line {start.line}, found {found}")
            self._skip_statement()
        return PhpAssignment(str(start.value), tuple(keys), value, start.line, value.line_end)

    def _skip_statement(self) -> None:
        """Skip to after the next `;` (or a closing `}`) at this nesting level."""
        depth = 0
        while (token := self._peek()) is not None:
            self.index += 1
            if token.type is not TokenType.PUNCT:
                continue
            if token.text in _OPENERS:
                depth += 1
            elif token.text in _CLOSERS:
                if depth == 0:
                    self._note(token.line, f"unbalanced {token.text!r}")
                    continue
                depth -= 1
                if depth == 0 and token.text == "}":
                    return
            elif token.text == ";" and depth == 0:
                return

    def _literal(self) -> PhpValue | None:
        token = self._peek()
        if token is None:
            return None
        nxt = self._peek(1)
        is_long_array = token.type is TokenType.NAME and str(token.value).lower() == "array" and self._is(nxt, "(")
        if (is_long_array or self._is(token, "[")) and self.depth >= _MAX_DEPTH:
            self._note(token.line, f"arrays nested deeper than {_MAX_DEPTH} levels")
            return None
        if is_long_array:
            self.index += 1
            return self._array(")")
        if self._is(token, "["):
            return self._array("]")
        if token.type in (TokenType.STRING, TokenType.NUMBER):
            self.index += 1
            return PhpScalar(token.value, token.line, token.end_line)
        if token.type is TokenType.NAME:
            constants: dict[str, bool | None] = {"true": True, "false": False, "null": None}
            name = str(token.value).lower()
            if name in constants:
                self.index += 1
                return PhpScalar(constants[name], token.line, token.end_line)
        if self._is(token, "-", "+") and nxt is not None and isinstance(nxt.value, int | float):
            self.index += 2
            return PhpScalar(-nxt.value if token.text == "-" else nxt.value, token.line, nxt.end_line)
        return None

    def _expression(self) -> PhpValue:
        start = self.index
        first = self._peek()
        if first is None:
            self._note(self.last_line, "expected a value, found the end of the file")
            return PhpOpaque("", self.last_line, self.last_line)
        if self._is(first, *_STOPS):
            self._note(first.line, f"expected a value, found {first.text!r}")
            return PhpOpaque("", first.line, first.line)
        mark = len(self.diagnostics)
        value = self._literal()
        nxt = self._peek()
        if value is not None and (nxt is None or self._is(nxt, *_STOPS)):
            return value
        if value is None and self.depth >= _MAX_DEPTH:
            mark = len(self.diagnostics)  # keep the nesting-limit note
        del self.diagnostics[mark:]
        self.index = start
        return self._opaque()

    def _opaque(self) -> PhpOpaque:
        start = self.index
        depth = 0
        while (token := self._peek()) is not None:
            if token.type is TokenType.PUNCT:
                if depth == 0 and token.text in _STOPS:
                    break
                if token.text in _OPENERS:
                    depth += 1
                elif token.text in _CLOSERS:
                    depth -= 1
            self.index += 1
        taken = self.tokens[start : self.index]
        source = " ".join(token.text for token in taken)
        preview = source if len(source) <= _OPAQUE_PREVIEW else source[: _OPAQUE_PREVIEW - 3] + "..."
        self._note(taken[0].line, f"not a PHP literal, kept as an opaque value: {preview}")
        if depth > 0:
            self._note(taken[0].line, "unexpected end of file inside an expression")
        return PhpOpaque(source, taken[0].line, taken[-1].end_line)

    def _array(self, closer: str) -> PhpArray:
        self.depth += 1
        try:
            return self._array_body(closer)
        finally:
            self.depth -= 1

    def _array_body(self, closer: str) -> PhpArray:
        opener = self.tokens[self.index]
        self.index += 1
        entries: list[PhpEntry] = []
        while True:
            token = self._peek()
            if token is None:
                self._note(opener.line, f"unexpected end of file: the array opened on line {opener.line} is not closed")
                return PhpArray(tuple(entries), opener.line, self.last_line)
            if self._is(token, closer):
                self.index += 1
                return PhpArray(tuple(entries), opener.line, token.end_line)
            if self._is(token, ";", *(_CLOSERS - {closer})):
                expected = f"expected {closer!r} to close the array opened on line {opener.line}"
                self._note(token.line, f"{expected}, found {token.text!r}")
                return PhpArray(tuple(entries), opener.line, token.line)
            entries.append(self._entry())
            token = self._peek()
            if self._is(token, ","):
                self.index += 1
            elif token is not None and not self._is(token, ";", *_CLOSERS):
                self._note(token.line, f"unexpected {token.text!r} in the array opened on line {opener.line}")
                self.index += 1

    def _entry(self) -> PhpEntry:
        first = self._expression()
        if not self._is(self._peek(), "=>"):
            return PhpEntry(None, first, first.line_start, first.line_end)
        self.index += 1
        if not isinstance(first, PhpScalar):
            self._note(first.line_start, "an array key that is not a string or number")
        value = self._expression()
        return PhpEntry(first, value, first.line_start, value.line_end)


def parse_php(text: str) -> PhpFile:
    """Read the top-level assignments of a PHP file; never raises."""
    tokens, diagnostics = tokenize(text)
    parser = _Parser(tokens, diagnostics)
    try:
        assignments = parser.file()
    except RecursionError:  # a safety net: _MAX_DEPTH keeps arrays well under the limit
        diagnostics.append(PhpDiagnostic(parser.last_line, "the file nests too deeply to read"))
        assignments = ()
    return PhpFile(assignments, tuple(sorted(diagnostics, key=lambda item: item.line)))
