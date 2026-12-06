"""Which parser reads which file of a repository: the parsers and their path globs per repository.

Every repository gets the Gaia defaults (each parser's own `path_globs`); the settings may replace a parser's globs
for one repository (`MNEMOSYNE_PARSER_GLOBS`). The model metadata parser's files are also what the convention
miners count, and the decision record parser's files are what decision-record claims are read from.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache

from app.parsers.base import Parser
from app.parsers.decision_records import DecisionRecordParser
from app.parsers.gaia_metadata import GaiaModelMetadataParser
from app.parsers.sql_ddl import SqlDdlParser

# Repository id -> parser name -> the globs that replace the parser's defaults for that repository.
GlobOverrides = Mapping[str, Mapping[str, Sequence[str]]]


@cache
def glob_pattern(glob: str) -> re.Pattern[str]:
    """A repository-relative glob as a regex: `*` and `?` stay inside one path segment, a `**` segment spans any
    number of segments (none included)."""
    segments = glob.split("/")
    regex = ""
    for index, segment in enumerate(segments):
        last = index == len(segments) - 1
        if segment == "**":
            regex += ".*" if last else "(?:[^/]+/)*"
            continue
        regex += "".join("[^/]*" if char == "*" else "[^/]" if char == "?" else re.escape(char) for char in segment) + (
            "" if last else "/"
        )
    return re.compile(regex)


def matches(path: str, globs: Sequence[str]) -> bool:
    return any(glob_pattern(glob).fullmatch(path) for glob in globs)


@dataclass(frozen=True)
class ParserBinding:
    parser: Parser
    globs: tuple[str, ...]


@dataclass(frozen=True)
class RepositoryParsers:
    """The parsers of one repository, in the order they are tried; the first whose globs match reads a file."""

    bindings: tuple[ParserBinding, ...]
    model_parser: str
    decision_parser: str | None = None

    def parser_for(self, path: str) -> Parser | None:
        for binding in self.bindings:
            if matches(path, binding.globs):
                return binding.parser
        return None

    def is_model_file(self, path: str) -> bool:
        """True when the model metadata parser reads `path` (the files the convention miners count)."""
        parser = self.parser_for(path)
        return parser is not None and parser.name == self.model_parser

    def is_decision_file(self, path: str) -> bool:
        """True when the decision record parser reads `path` (the files decision-record claims are read from)."""
        parser = self.parser_for(path)
        return parser is not None and parser.name == self.decision_parser


class ParserRegistry:
    """The parsers every repository is read with, and the per-repository glob overrides."""

    def __init__(
        self,
        parsers: Sequence[Parser],
        model_parser: str,
        overrides: GlobOverrides | None = None,
        decision_parser: str | None = None,
    ) -> None:
        names = [parser.name for parser in parsers]
        if len(set(names)) != len(names):
            raise ValueError("parser names must be unique")
        if model_parser not in names:
            raise ValueError(f"the model parser {model_parser!r} is not one of the parsers")
        if decision_parser is not None and decision_parser not in names:
            raise ValueError(f"the decision parser {decision_parser!r} is not one of the parsers")
        overrides = overrides or {}
        for repository_id, by_parser in overrides.items():
            unknown = sorted(set(by_parser) - set(names))
            if unknown:
                raise ValueError(f"the glob overrides of repository {repository_id!r} name unknown parsers {unknown}")
        self._parsers = tuple(parsers)
        self._model_parser = model_parser
        self._decision_parser = decision_parser
        self._overrides = {repository: dict(by_parser) for repository, by_parser in overrides.items()}

    def for_repository(self, repository_id: str) -> RepositoryParsers:
        overrides = self._overrides.get(repository_id, {})
        bindings = tuple(
            ParserBinding(parser, tuple(overrides.get(parser.name, parser.path_globs))) for parser in self._parsers
        )
        return RepositoryParsers(bindings, self._model_parser, self._decision_parser)


def default_registry(overrides: GlobOverrides | None = None) -> ParserRegistry:
    """The v1 parsers: Gaia model metadata, SQL DDL and decision records."""
    metadata, decisions = GaiaModelMetadataParser(), DecisionRecordParser()
    return ParserRegistry((metadata, SqlDdlParser(), decisions), metadata.name, overrides, decisions.name)
