"""Token diff of a suggestion and the text kept (D-014): which words and identifiers were substituted.

Text is split into words (runs of word characters, so `createdAt`, `created_at` and `dateCreated` are one token
each) and single punctuation characters; whitespace is not a token, so a change of spacing or line breaks is no
change. A substitution is a replaced run of tokens with as many words on both sides, paired in order, where the old
word became rarer and the new one more common: moving words around (a reorder) substitutes nothing.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

_TOKEN = re.compile(r"\w+|[^\w\s]")


@dataclass(frozen=True)
class Token:
    text: str
    offset: int

    @property
    def is_word(self) -> bool:
        return bool(self.text[0].isalnum() or self.text[0] == "_") and not self.text.isdigit()


@dataclass(frozen=True)
class Substitution:
    """`source` at `suggested_offset` in the suggestion became `target` at `kept_offset` in the kept text."""

    source: str
    target: str
    suggested_offset: int
    kept_offset: int


@dataclass(frozen=True)
class TokenDiff:
    substitutions: tuple[Substitution, ...]
    # Words in the runs the diff found equal on both sides: kept as they were suggested.
    unchanged: frozenset[str]

    @property
    def pairs(self) -> frozenset[tuple[str, str]]:
        return frozenset((item.source, item.target) for item in self.substitutions)


def tokenize(text: str) -> list[Token]:
    normalised = unicodedata.normalize("NFC", text)
    return [Token(match.group(), match.start()) for match in _TOKEN.finditer(normalised)]


def words(text: str) -> frozenset[str]:
    return frozenset(token.text for token in tokenize(text) if token.is_word)


def diff(suggested: str, kept: str) -> TokenDiff:
    before = tokenize(suggested)
    after = tokenize(kept)
    matcher = SequenceMatcher(None, [t.text for t in before], [t.text for t in after], autojunk=False)
    candidates: list[Substitution] = []
    unchanged: set[str] = set()
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            unchanged.update(t.text for t in before[i1:i2] if t.is_word)
        elif tag == "replace":
            candidates.extend(_paired(before[i1:i2], after[j1:j2]))
    return TokenDiff(tuple(_real(candidates, before, after)), frozenset(unchanged))


def _paired(old: list[Token], new: list[Token]) -> list[Substitution]:
    old_words = [t for t in old if t.is_word]
    new_words = [t for t in new if t.is_word]
    if len(old_words) != len(new_words):
        return []
    return [
        Substitution(a.text, b.text, a.offset, b.offset)
        for a, b in zip(old_words, new_words, strict=True)
        if a.text != b.text
    ]


def _real(candidates: list[Substitution], before: list[Token], after: list[Token]) -> list[Substitution]:
    """Keeps the pairs whose old word lost occurrences and whose new word gained some."""
    old_counts = Counter(t.text for t in before if t.is_word)
    new_counts = Counter(t.text for t in after if t.is_word)
    return [
        item
        for item in candidates
        if new_counts[item.source] < old_counts[item.source] and new_counts[item.target] > old_counts[item.target]
    ]
