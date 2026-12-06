"""The sentence rules of D-012: code spans next to fixed phrases.

- `` `Model` has `a`, `b` and `c` `` → `has_field` for each listed field;
- `` `Model` has no `a` field (and no `b` field) ``, "There is no `a` field" → `lacks_field`;
- `` `a` is a varchar ``, `` `Model.a` is a varchar `` → `field_type` (the type as written);
- a role phrase of the D-008 lexicon followed in its clause by one of that role's field names ("the creator is
  `createdUser`") → `role_name`.

A sentence names its model with an explicit code span (`` `Issue` has ``, `` `Issue.statusId` ``); "it" and the
sentences without a model use the context: the last model named before them in the section, else the section's
heading. Without a context those give no claim. A sentence the rules do not recognise gives no claim.
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from app.claims.document import CodeSpan, Span, TextBlock
from app.claims.statements import FIELD_NAME, MODEL_NAME, Statement
from app.conventions.roles import RoleLexicon
from app.domain.claims import ClaimPredicate
from app.domain.conventions import FieldRole

_QUALIFIED = re.compile(r"(?P<model>[A-Z][A-Za-z0-9_]*)\.(?P<field>[a-z_][A-Za-z0-9_]*)")

# In the shape of a sentence each code span is replaced by \x01<index>\x02.
_CODE = r"\x01\d+\x02"
_SUBJECT = r"(?:\x01(?P<subject>\d+)\x02|\b(?P<it>[Ii]t))"
_LIST_SEPARATOR = r"(?:\s*\([^()\x01\x02]*\))?(?:\s*,\s*(?:and\s+)?|\s+and\s+)"
_HAS = re.compile(rf"{_SUBJECT}\s+has\s+(?P<items>{_CODE}(?:{_LIST_SEPARATOR}{_CODE})*)")
_HAS_NO = re.compile(rf"{_SUBJECT}\s+has\s+no\s+(?P<items>{_CODE}\s+field(?:\s+and\s+no\s+{_CODE}\s+field)*)")
_THERE_IS_NO = re.compile(rf"\b[Tt]here\s+is\s+no\s+(?P<items>{_CODE})\s+field\b")
_IS_A = re.compile(r"\x01(?P<field>\d+)\x02\s+is\s+an?\s+(?P<type>[A-Za-z][A-Za-z0-9_]*)\b")
_CODE_INDEX = re.compile(r"\x01(\d+)\x02")
_CLAUSE_END = re.compile(r"[;:]")
_SENTENCE_END = re.compile(r"[.!?]+(?=\s|$)")

ROLE_PHRASES: Mapping[FieldRole, re.Pattern[str]] = {
    FieldRole.SOFT_DELETE: re.compile(r"\bsoft[- ]delete\b", re.IGNORECASE),
    FieldRole.CREATION_TIME: re.compile(r"\bcreation time\b", re.IGNORECASE),
    FieldRole.CREATOR: re.compile(r"\bcreator\b", re.IGNORECASE),
    FieldRole.MODIFICATION_TIME: re.compile(r"\bmodification time\b", re.IGNORECASE),
    FieldRole.MODIFIER: re.compile(r"\bmodifier\b", re.IGNORECASE),
}


@dataclass(frozen=True)
class Sentence:
    span: Span
    code: tuple[CodeSpan, ...]


def split_sentences(text: str, block: TextBlock) -> Iterator[Sentence]:
    """The block's sentences, ending at `.`, `!` or `?` before a space or the end, never inside a code span."""
    inside_code = {p for code in block.code for p in range(code.outer.start, code.outer.end)}
    start = block.span.start
    ends = [
        match.end()
        for match in _SENTENCE_END.finditer(text, block.span.start, block.span.end)
        if match.start() not in inside_code
    ]
    for end in [*ends, block.span.end]:
        while start < end and text[start].isspace():
            start += 1
        stop = end
        while stop > start and text[stop - 1].isspace():
            stop -= 1
        if stop > start:
            yield Sentence(Span(start, stop), tuple(c for c in block.code if start <= c.outer.start < stop))
        start = end


@dataclass(frozen=True)
class _Event:
    position: int
    subject: str | None  # an explicit model: it becomes the context from here on
    model: str | None  # None: the claim is about the context
    predicate: ClaimPredicate | None = None
    value: dict[str, str] | None = None


class SentenceRules:
    def __init__(self, lexicon: Mapping[FieldRole, RoleLexicon]) -> None:
        self._lexicon = lexicon

    def read(self, text: str, sentence: Sentence, context: str | None) -> tuple[list[Statement], str | None]:
        """The statements of one sentence and the context after it."""
        shape, codes = _shape(text, sentence)
        events = [
            *self._has(shape, codes),
            *self._lacks(shape, codes),
            *_types(shape, codes),
            *self._roles(shape, codes),
        ]
        statements: list[Statement] = []
        for event in sorted(events, key=lambda e: (e.position, e.subject is None)):
            if event.subject is not None:
                context = event.subject
                continue
            model = event.model or context
            if model is not None and event.predicate is not None and event.value is not None:
                statements.append(Statement(model, event.predicate, event.value))
        return statements, context

    def _has(self, shape: str, codes: list[str]) -> Iterator[_Event]:
        yield from _listing(_HAS, ClaimPredicate.HAS_FIELD, shape, codes)

    def _lacks(self, shape: str, codes: list[str]) -> Iterator[_Event]:
        yield from _listing(_HAS_NO, ClaimPredicate.LACKS_FIELD, shape, codes)
        for match in _THERE_IS_NO.finditer(shape):
            yield from _fields(match, None, ClaimPredicate.LACKS_FIELD, codes)

    def _roles(self, shape: str, codes: list[str]) -> Iterator[_Event]:
        clause_starts = [0, *(m.end() for m in _CLAUSE_END.finditer(shape))]
        clause_ends = [*(m.start() for m in _CLAUSE_END.finditer(shape)), len(shape)]
        for clause_start, clause_end in zip(clause_starts, clause_ends, strict=True):
            for role, phrase in ROLE_PHRASES.items():
                for match in phrase.finditer(shape, clause_start, clause_end):
                    code = _CODE_INDEX.search(shape, match.end(), clause_end)
                    if code is not None and codes[int(code.group(1))] in self._lexicon[role].variants:
                        value = {"role": role.value, "field": codes[int(code.group(1))]}
                        yield _Event(match.start(), None, None, ClaimPredicate.ROLE_NAME, value)


def _shape(text: str, sentence: Sentence) -> tuple[str, list[str]]:
    parts: list[str] = []
    codes: list[str] = []
    position = sentence.span.start
    for code in sentence.code:
        parts.append(text[position : code.outer.start])
        parts.append(f"\x01{len(codes)}\x02")
        codes.append(text[code.inner.start : code.inner.end])
        position = code.outer.end
    parts.append(text[position : sentence.span.end])
    return "".join(parts), codes


def _listing(pattern: re.Pattern[str], predicate: ClaimPredicate, shape: str, codes: list[str]) -> Iterator[_Event]:
    for match in pattern.finditer(shape):
        model: str | None = None
        if match.group("subject") is not None:
            model = codes[int(match.group("subject"))]
            if not MODEL_NAME.fullmatch(model):
                continue
            yield _Event(match.start(), model, None)
        yield from _fields(match, model, predicate, codes)


def _fields(match: re.Match[str], model: str | None, predicate: ClaimPredicate, codes: list[str]) -> Iterator[_Event]:
    for index in _CODE_INDEX.findall(match.group("items")):
        field = codes[int(index)]
        if FIELD_NAME.fullmatch(field):
            yield _Event(match.start(), None, model, predicate, {"field": field})


def _types(shape: str, codes: list[str]) -> Iterator[_Event]:
    for match in _IS_A.finditer(shape):
        code = codes[int(match.group("field"))]
        qualified = _QUALIFIED.fullmatch(code)
        model, field = (qualified.group("model"), qualified.group("field")) if qualified else (None, code)
        if FIELD_NAME.fullmatch(field):
            yield _Event(
                match.start(), None, model, ClaimPredicate.FIELD_TYPE, {"field": field, "type": match.group("type")}
            )
