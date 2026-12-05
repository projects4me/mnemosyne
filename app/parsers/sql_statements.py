"""Split SQL text into statements with their line numbers, without being fooled by quotes, comments or dollar bodies.

A semicolon inside a string, a quoted identifier, a comment or a dollar-quoted body (`DO $$ ... $$`) does not end a
statement. Comments are blanked (newlines kept) so the statement text keeps its line structure. A quote or comment
that never closes ends the scan with a `SplitProblem`: the statements before it are still returned.
"""

import re
from dataclasses import dataclass

_DOLLAR_TAG = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")


@dataclass(frozen=True)
class Statement:
    """One statement without its semicolon; lines are 1-based and inclusive, from its first word to its last."""

    text: str
    line_start: int
    line_end: int


@dataclass(frozen=True)
class SplitProblem:
    line: int
    message: str


@dataclass(frozen=True)
class SplitResult:
    statements: tuple[Statement, ...]
    problem: SplitProblem | None = None


class _Scanner:
    def __init__(self, text: str) -> None:
        self._text = text
        self._pos = 0
        self._line = 1
        self._statements: list[Statement] = []
        self._buffer: list[str] = []
        self._start_line: int | None = None
        self._end_line = 1

    def run(self) -> SplitResult:
        problem = None
        while self._pos < len(self._text) and problem is None:
            problem = self._step()
        if problem is None:
            self._flush()
        return SplitResult(tuple(self._statements), problem)

    def _step(self) -> SplitProblem | None:
        text, pos = self._text, self._pos
        char = text[pos]
        if text.startswith("--", pos):
            self._skip_line_comment()
        elif text.startswith("/*", pos):
            return self._skip_block_comment()
        elif char in "'\"":
            return self._copy_quoted(char)
        elif char == "$" and not self._in_word(pos) and (tag := _DOLLAR_TAG.match(text, pos)):
            return self._copy_dollar_body(tag.group())
        elif char == ";":
            self._flush()
            self._pos += 1
        else:
            self._take(char)
            self._pos += 1
        return None

    def _in_word(self, pos: int) -> bool:
        """True when the character before ``pos`` is part of an identifier, so a ``$`` there is not a tag."""
        return pos > 0 and (self._text[pos - 1].isalnum() or self._text[pos - 1] in "_$")

    def _take(self, char: str) -> None:
        if char == "\n":
            self._buffer.append(char)
            self._line += 1
            return
        if not char.isspace():
            if self._start_line is None:
                self._start_line = self._line
            self._end_line = self._line
        self._buffer.append(char)

    def _flush(self) -> None:
        if self._start_line is not None:
            self._statements.append(Statement("".join(self._buffer).strip(), self._start_line, self._end_line))
        self._buffer = []
        self._start_line = None

    def _skip_line_comment(self) -> None:
        end = self._text.find("\n", self._pos)
        self._pos = len(self._text) if end == -1 else end

    def _skip_block_comment(self) -> SplitProblem | None:
        opened = self._line
        depth = 0
        while self._pos < len(self._text):
            if self._text.startswith("/*", self._pos):
                depth += 1
                self._pos += 2
            elif self._text.startswith("*/", self._pos):
                depth -= 1
                self._pos += 2
                if depth == 0:
                    self._buffer.append(" ")
                    return None
            else:
                if self._text[self._pos] == "\n":
                    self._buffer.append("\n")
                    self._line += 1
                self._pos += 1
        return SplitProblem(opened, "unterminated block comment")

    def _copy_quoted(self, quote: str) -> SplitProblem | None:
        opened = self._line
        self._take(quote)
        self._pos += 1
        while self._pos < len(self._text):
            char = self._text[self._pos]
            self._take(char)
            self._pos += 1
            if char == quote:
                if self._text.startswith(quote, self._pos):  # a doubled quote is a literal quote
                    self._take(quote)
                    self._pos += 1
                    continue
                return None
        what = "string" if quote == "'" else "quoted identifier"
        return SplitProblem(opened, f"unterminated {what}")

    def _copy_dollar_body(self, tag: str) -> SplitProblem | None:
        opened = self._line
        end = self._text.find(tag, self._pos + len(tag))
        if end == -1:
            return SplitProblem(opened, f"unterminated dollar-quoted body {tag}")
        for char in self._text[self._pos : end + len(tag)]:
            self._take(char)
        self._pos = end + len(tag)
        return None


def split_statements(text: str) -> SplitResult:
    return _Scanner(text).run()
