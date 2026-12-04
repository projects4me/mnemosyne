"""The parser interface: one source format in, facts and diagnostics out.

Parsers are deterministic and never raise on bad input: malformed input is reported as a `Diagnostic` and the
parser returns what it could read (D-006 needs every parser to give the same answer for the same input).
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.domain.facts import Fact


@dataclass(frozen=True)
class SourceFile:
    """One file at one commit: what a parser needs to read it and to point its evidence at it."""

    repository: str
    commit: str
    path: str
    text: str


@dataclass(frozen=True)
class Diagnostic:
    """Why (part of) a file could not be read; `line` is 1-based, or None when it concerns the whole file."""

    path: str
    line: int | None
    message: str

    def __post_init__(self) -> None:
        if self.line is not None and self.line < 1:
            raise ValueError(f"diagnostic line {self.line} is not 1-based")


@dataclass(frozen=True)
class ParseResult:
    facts: tuple[Fact, ...] = field(default=())
    diagnostics: tuple[Diagnostic, ...] = field(default=())


class Parser(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """A stable name for logs and the build journal."""

    @property
    @abstractmethod
    def path_globs(self) -> tuple[str, ...]:
        """Repository-relative glob patterns of the files this parser reads (e.g. `app/metadata/model/*.php`)."""

    @abstractmethod
    def parse(self, source: SourceFile) -> ParseResult:
        """Read one file; report bad input as diagnostics, never raise."""
