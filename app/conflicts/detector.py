"""The conflict detector (D-013): the claims that contradict a code fact, and the pairs of claims that contradict each
other.

Pure domain logic: claims and facts in, conflicts out, the same conflicts in the same order whatever order they came
in. Names compare without case or snake/camel spelling and types through their synonyms (`app.conflicts.names`).

- claim vs fact, per repository and only for a model the repository has (a planned model gives none):
  `has_field` where the model has no such field, `lacks_field` where it has one, `field_type` with another type than
  the field's, `role_name` naming another field than the one the code gives that role.
- claim vs claim, between claims from different records: `has_field` against `lacks_field` of one field, two types
  for one field, two fields for one role of a model.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from itertools import combinations

from app.conflicts.names import field_of, model_of, same_name, same_type
from app.domain.claims import Claim, ClaimPredicate
from app.domain.conflicts import Conflict, ConflictKind
from app.domain.facts import Evidence, Fact, JsonValue, Kind

FieldKey = tuple[str, str]  # (model, field) in their same_name forms


def _text(value: JsonValue, key: str) -> str | None:
    item = value.get(key) if isinstance(value, dict) else None
    return item if isinstance(item, str) and item else None


class RepositoryCode:
    """The code facts of one repository, looked up by model and field names in their `same_name` forms."""

    def __init__(self, repository: str, facts: Iterable[Fact]) -> None:
        self.repository = repository
        self.models: dict[str, list[Fact]] = defaultdict(list)
        self.fields: dict[FieldKey, list[Fact]] = defaultdict(list)
        self.types: dict[FieldKey, list[Fact]] = defaultdict(list)
        self.roles: dict[FieldKey, list[Fact]] = defaultdict(list)  # (model, role) -> the fields with that role
        for fact in sorted(facts, key=lambda item: item.identity):
            self._add(fact)

    def _add(self, fact: Fact) -> None:
        model = model_of(fact.subject)
        if fact.kind is Kind.MODEL:
            self.models[model].append(fact)
            field = _text(fact.value, "field")
            absent = isinstance(fact.value, dict) and fact.value.get("present") is False
            if fact.predicate == "has_field" and field and not absent:
                self.fields[(model, same_name(field))].append(fact)
        elif fact.kind is Kind.FIELD:
            key = (model, field_of(fact.subject))
            if fact.predicate == "type" and _text(fact.value, "type"):
                self.types[key].append(fact)
            role = _text(fact.value, "role")
            if fact.predicate == "field_role" and role:
                self.roles[(model, same_name(role))].append(fact)

    def missing_field(self, model: str, field: str) -> Fact:
        """The `has_field` fact side for a field the model lacks: `present: false`, with the model's evidence (per
        file, the lines from its first fact to its last)."""
        facts = self.models[model]
        spans: dict[tuple[str, str], tuple[int, int]] = {}
        for item in (evidence for fact in facts for evidence in fact.evidence):
            if item.repository == self.repository:
                start, end = spans.get((item.commit, item.path), (item.line_start, item.line_end))
                spans[(item.commit, item.path)] = (min(start, item.line_start), max(end, item.line_end))
        evidence = tuple(
            Evidence(self.repository, commit, path, start, end)
            for (commit, path), (start, end) in sorted(spans.items())
        )
        subject = min(fact.subject for fact in facts)
        return Fact(subject, "has_field", {"field": field, "present": False}, Kind.MODEL, evidence)


def _repositories(facts: Iterable[Fact]) -> list[RepositoryCode]:
    by_repository: dict[str, list[Fact]] = defaultdict(list)
    for fact in facts:
        for repository in sorted({item.repository for item in fact.evidence}):
            by_repository[repository].append(fact)
    return [RepositoryCode(repository, by_repository[repository]) for repository in sorted(by_repository)]


def _unique(claims: Iterable[Claim]) -> list[Claim]:
    """One claim per identity (the same statement read twice from one field keeps its first place in the text)."""
    first: dict[str, Claim] = {}
    for claim in claims:
        kept = first.get(claim.identity)
        if kept is None or (claim.source.offset_start, claim.quote) < (kept.source.offset_start, kept.quote):
            first[claim.identity] = claim
    return [first[identity] for identity in sorted(first)]


def _against_code(claim: Claim, code: RepositoryCode) -> Iterator[Fact]:
    """The facts of one repository that `claim` contradicts."""
    model = model_of(claim.subject)
    if model not in code.models:
        return
    field = str(claim.value["field"])
    key = (model, same_name(field))
    if claim.predicate is ClaimPredicate.HAS_FIELD:
        if key not in code.fields:
            yield code.missing_field(model, field)
    elif claim.predicate is ClaimPredicate.LACKS_FIELD:
        yield from code.fields.get(key, [])
    elif claim.predicate is ClaimPredicate.FIELD_TYPE:
        claimed = same_type(str(claim.value["type"]))
        yield from (fact for fact in code.types.get(key, []) if same_type(str(_text(fact.value, "type"))) != claimed)
    else:
        holders = code.roles.get((model, same_name(str(claim.value["role"]))), [])
        if all(field_of(fact.subject) != key[1] for fact in holders):
            yield from holders


def _statement(claim: Claim) -> tuple[tuple[str, str, str], str]:
    """What a claim is about and what it says of it: two claims about the same thing that say different things
    conflict."""
    value = claim.value
    model = model_of(claim.subject)
    if claim.predicate is ClaimPredicate.FIELD_TYPE:
        return ("type", model, same_name(str(value["field"]))), same_type(str(value["type"]))
    if claim.predicate is ClaimPredicate.ROLE_NAME:
        return ("role", model, same_name(str(value["role"]))), same_name(str(value["field"]))
    return ("field", model, same_name(str(value["field"]))), claim.predicate.value


def _record(claim: Claim) -> tuple[str, str]:
    return claim.source.type.value, claim.source.record


def _answer_order(conflict: Conflict) -> tuple[str, str, str, str]:
    return conflict.subject, conflict.kind.value, conflict.predicate.value, conflict.identity


class ConflictDetector:
    """Finds the conflicts among claims and code facts (D-013)."""

    def detect(self, claims: Iterable[Claim], facts: Iterable[Fact]) -> tuple[Conflict, ...]:
        unique = _unique(claims)
        found = {conflict.identity: conflict for conflict in self._claims_vs_facts(unique, list(facts))}
        found.update((conflict.identity, conflict) for conflict in self._claims_vs_claims(unique))
        return tuple(sorted(found.values(), key=_answer_order))

    @staticmethod
    def _claims_vs_facts(claims: list[Claim], facts: list[Fact]) -> Iterator[Conflict]:
        for code in _repositories(facts):
            for claim in claims:
                for fact in _against_code(claim, code):
                    yield Conflict(ConflictKind.CLAIM_VS_FACT, claim.subject, claim.predicate, (claim, fact))

    @staticmethod
    def _claims_vs_claims(claims: list[Claim]) -> Iterator[Conflict]:
        groups: dict[tuple[str, str, str], list[tuple[str, Claim]]] = defaultdict(list)
        for claim in claims:
            about, says = _statement(claim)
            groups[about].append((says, claim))
        for about, statements in groups.items():
            predicate = ClaimPredicate.HAS_FIELD if about[0] == "field" else statements[0][1].predicate
            for (says, first), (other, second) in combinations(statements, 2):
                # `claims` is in identity order, so `first` is the side a Conflict puts first and its subject leads.
                if says != other and _record(first) != _record(second):
                    yield Conflict(ConflictKind.CLAIM_VS_CLAIM, first.subject, predicate, (first, second))
