"""The rule-based claim extractor (D-012): a record's text in, its claims and diagnostics out.

It reads the text into blocks (HTML with its plain text, or markdown and plain record text), walks them keeping the
model the current section is about, and applies the table and sentence rules. Bad input gives diagnostics and the
claims that could still be read; it never raises. The same text always gives the same claims.
"""

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from app.claims.document import BlockKind, ClaimDiagnostic, Document, Span, TableBlock, TextBlock
from app.claims.html_reader import read_html
from app.claims.markdown_reader import read_markdown
from app.claims.sentences import SentenceRules, split_sentences
from app.claims.statements import MODEL_NAME, Statement
from app.claims.subjects import SubjectNames
from app.claims.tables import read_field_table
from app.conventions.roles import RoleLexicon
from app.domain.claims import MAX_QUOTE_LENGTH, Claim, ClaimPredicate, SourceRef, SourceType
from app.domain.conventions import FieldRole

MAX_TEXT_LENGTH = 1_000_000  # code points; a longer text is not read
_HAS_AFTER = re.compile(r"\s+has\b")


@dataclass(frozen=True)
class ClaimSource:
    """One field of one record: its plain text, what it is, and where claims read from it point.

    A doc gives its `html` too: it is read for structure and offsets point into `text` (its plain text). Without
    `html` the text is read as markdown (a decision record, or the plain text of an issue or comment).
    """

    type: SourceType
    field: str
    text: str
    html: str | None = None
    gaia_id: str | None = None
    project_id: str | None = None
    path: str | None = None

    def __post_init__(self) -> None:
        self.ref(Span(0, 1))  # a source that no claim could point at is a caller's mistake

    def ref(self, span: Span) -> SourceRef:
        return SourceRef(self.type, self.field, span.start, span.end, self.gaia_id, self.project_id, self.path)


@dataclass(frozen=True)
class Extraction:
    claims: tuple[Claim, ...] = ()
    diagnostics: tuple[ClaimDiagnostic, ...] = ()


class ClaimExtractor:
    def __init__(self, known_models: Iterable[str], lexicon: Mapping[FieldRole, RoleLexicon]) -> None:
        self._known_models = frozenset(known_models)
        self._rules = SentenceRules(lexicon)

    def extract(self, source: ClaimSource) -> Extraction:
        if len(source.text) > MAX_TEXT_LENGTH or len(source.html or "") > MAX_TEXT_LENGTH:
            return Extraction(
                diagnostics=(ClaimDiagnostic(f"text longer than {MAX_TEXT_LENGTH} characters; not read"),)
            )
        document = read_html(source.html, source.text) if source.html is not None else read_markdown(source.text)
        claims, diagnostics = _Walk(document, source, self._rules, self._names(document)).run()
        return Extraction(claims, (*document.diagnostics, *diagnostics))

    def _names(self, document: Document) -> SubjectNames:
        """The code's models plus the names the text uses as models (`` `Notificationrule` has … ``)."""
        text = document.text
        named = {
            text[code.inner.start : code.inner.end]
            for block in document.blocks
            if isinstance(block, TextBlock)
            for code in block.code
            if _HAS_AFTER.match(text, code.outer.end) and MODEL_NAME.fullmatch(text[code.inner.start : code.inner.end])
        }
        return SubjectNames(self._known_models, named)


class _Walk:
    """One pass over a document's blocks, keeping the model the current section is about."""

    def __init__(self, document: Document, source: ClaimSource, rules: SentenceRules, names: SubjectNames) -> None:
        self._document, self._source, self._rules, self._names = document, source, rules, names
        self._claims: dict[str, Claim] = {}
        self._diagnostics: list[ClaimDiagnostic] = []

    def run(self) -> tuple[tuple[Claim, ...], tuple[ClaimDiagnostic, ...]]:
        text = self._document.text
        context: str | None = None
        for block in self._document.blocks:
            if isinstance(block, TableBlock):
                if context is not None:
                    self._table(block, context)
            elif block.kind is not BlockKind.PROSE:
                context = self._names.model_in(text[block.span.start : block.span.end])
            else:
                context = self._prose(block, context)
        return tuple(self._claims.values()), tuple(self._diagnostics)

    def _table(self, table: TableBlock, model: str) -> None:
        reading = read_field_table(self._document.text, table, model)
        if reading.diagnostic is not None:
            self._diagnostics.append(reading.diagnostic)
        for statement, span in reading.statements:
            self._add(statement, span)

    def _prose(self, block: TextBlock, context: str | None) -> str | None:
        for sentence in split_sentences(self._document.text, block):
            if sentence.span.end - sentence.span.start > MAX_QUOTE_LENGTH:
                if sentence.code:
                    self._diagnostics.append(
                        ClaimDiagnostic(
                            f"sentence longer than {MAX_QUOTE_LENGTH} characters; no claims read from it",
                            sentence.span.start,
                        )
                    )
                continue
            statements, context = self._rules.read(self._document.text, sentence, context)
            for statement in statements:
                self._add(statement, sentence.span)
        return context

    def _add(self, statement: Statement, span: Span) -> None:
        if span.end - span.start > MAX_QUOTE_LENGTH:
            self._diagnostics.append(ClaimDiagnostic("quote longer than its limit; claim left out", span.start))
            return
        subject = (
            f"field:{statement.model}.{statement.value['field']}"
            if statement.predicate is ClaimPredicate.FIELD_TYPE
            else f"model:{statement.model}"
        )
        quote = self._document.text[span.start : span.end]
        claim = Claim(subject, statement.predicate, dict(statement.value), quote, self._source.ref(span))
        self._claims.setdefault(claim.identity, claim)


# An extractor for the models current at build time: what a build resolves claim subjects against.
ExtractorFor = Callable[[Iterable[str]], ClaimExtractor]
