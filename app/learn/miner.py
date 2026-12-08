"""Mines candidate rules from stored suggestion outcomes (D-014). Pure: same outcomes in any order, same rules.

Per project, a substitution `source → target` found in the edits of at least `min_support` distinct suggestions
becomes a candidate rule. `support` counts edited suggestions that made it; `contradictions` counts the others
that kept `source` (an accepted suggestion with `source` in it, an edit that left `source` unchanged) or changed
`target` back to `source`. Rejections keep no text, so they count toward neither. Nothing here makes a rule a
convention or a fact: there is no promotion path.
"""

import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from app.domain.candidate_rule import CandidateRule, RuleExample
from app.domain.feedback import Feedback, Outcome
from app.learn.diff import TokenDiff, diff, words

MAX_EXAMPLES = 3
# The longest example quote, in characters; a longer line is cut to this window around the change.
MAX_QUOTE_CHARS = 200


@dataclass(frozen=True)
class _Observed:
    """What one suggestion shows: the substitutions it made and the words it kept as suggested."""

    feedback: Feedback
    edit: TokenDiff | None
    kept_words: frozenset[str]

    def supports(self, pair: tuple[str, str]) -> bool:
        return self.edit is not None and pair in self.edit.pairs

    def contradicts(self, pair: tuple[str, str]) -> bool:
        source, target = pair
        if self.edit is None:
            return source in self.kept_words
        if self.supports(pair):
            return False
        return (target, source) in self.edit.pairs or source in self.edit.unchanged


def mine(outcomes: Iterable[Feedback], min_support: int, max_examples: int = MAX_EXAMPLES) -> list[CandidateRule]:
    """The candidate rules of every project in `outcomes`, highest support first."""
    by_project: dict[str, dict[str, Feedback]] = defaultdict(dict)
    for item in outcomes:
        by_project[item.project_id].setdefault(item.suggestion_id, item)
    rules: list[CandidateRule] = []
    for project_id in sorted(by_project):
        project = by_project[project_id]
        observed = [_observe(project[key]) for key in sorted(project)]
        rules.extend(_project_rules(project_id, observed, min_support, max_examples))
    return sorted(rules, key=lambda rule: (-rule.support, rule.project_id, rule.source, rule.target))


def _observe(item: Feedback) -> _Observed:
    if item.outcome is Outcome.EDITED:
        return _Observed(item, diff(item.suggested, item.kept), frozenset())
    if item.outcome is Outcome.ACCEPTED:
        return _Observed(item, None, words(item.kept))
    if item.outcome is Outcome.EXPIRED:
        return _Observed(item, None, frozenset())  # never seen by the user: nothing learned
    return _Observed(item, None, frozenset())  # rejected: nothing kept, nothing learned


def _project_rules(
    project_id: str, observed: list[_Observed], min_support: int, max_examples: int
) -> list[CandidateRule]:
    supporters: dict[tuple[str, str], list[tuple[Feedback, TokenDiff]]] = defaultdict(list)
    for item in observed:
        if item.edit is not None:
            for pair in item.edit.pairs:
                supporters[pair].append((item.feedback, item.edit))
    rules = []
    for pair, items in supporters.items():
        if len(items) < min_support:
            continue
        rules.append(
            CandidateRule(
                project_id,
                pair[0],
                pair[1],
                support=len(items),
                contradictions=sum(1 for item in observed if item.contradicts(pair)),
                examples=tuple(_example(item, edit, pair) for item, edit in items[:max_examples]),
            )
        )
    return rules


def _example(item: Feedback, edit: TokenDiff, pair: tuple[str, str]) -> RuleExample:
    change = next(s for s in edit.substitutions if (s.source, s.target) == pair)
    return RuleExample(
        item.suggestion_id,
        item.doc_id,
        suggested=quote(item.suggested, change.suggested_offset),
        kept=quote(item.kept, change.kept_offset),
    )


def quote(text: str, offset: int) -> str:
    """The line of `text` (normalised as the diff saw it) around `offset`, cut to `MAX_QUOTE_CHARS`."""
    normalised = unicodedata.normalize("NFC", text)
    start = normalised.rfind("\n", 0, offset) + 1
    end = normalised.find("\n", offset)
    line = normalised[start : len(normalised) if end == -1 else end]
    if len(line) <= MAX_QUOTE_CHARS:
        return line.strip()
    left = max(0, min(offset - start - MAX_QUOTE_CHARS // 2, len(line) - MAX_QUOTE_CHARS))
    return line[left : left + MAX_QUOTE_CHARS].strip()
