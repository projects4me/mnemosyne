"""The conflict detector on the frozen corpora: the hand-checked claims of tests/corpus/gaia-records against the
hand-checked facts of tests/corpus/expected/models give exactly expected-conflicts.json, in whatever order they come."""

import random

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.conflicts.detector import ConflictDetector
from app.domain.claims import Claim
from app.domain.conflicts import Conflict
from app.domain.facts import Fact, JsonValue
from app.serialisation.contract_json import claim_to_json, fact_to_json
from tests.corpus_helpers import EXPECTED, EXPECTED_CLAIMS, RECORDS, load_claims, load_facts, read_json

CLAIMS = [claim for path in sorted(EXPECTED_CLAIMS.glob("*/*.json")) for claim in load_claims(path)]
FACTS = [fact for path in sorted((EXPECTED / "models").glob("*.json")) for fact in load_facts(path)]
DETECTOR = ConflictDetector()


def side_to_json(side: Claim | Fact) -> dict[str, JsonValue]:
    if isinstance(side, Claim):
        return {"role": "claim", **claim_to_json(side)}
    return {"role": "fact", **fact_to_json(side)}


def conflict_to_json(conflict: Conflict) -> dict[str, JsonValue]:
    return {
        "kind": conflict.kind.value,
        "subject": conflict.subject,
        "predicate": conflict.predicate.value,
        "sides": [side_to_json(side) for side in conflict.sides],
    }


def test_the_corpus_gives_exactly_the_hand_checked_conflicts_in_order() -> None:
    assert len(CLAIMS) == 189
    got = [conflict_to_json(conflict) for conflict in DETECTOR.detect(CLAIMS, FACTS)]
    assert got == read_json(RECORDS / "expected-conflicts.json")


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(claims=st.permutations(CLAIMS), facts=st.permutations(FACTS))
def test_the_order_of_claims_and_facts_does_not_change_the_answer(claims: list[Claim], facts: list[Fact]) -> None:
    assert DETECTOR.detect(claims, facts) == DETECTOR.detect(CLAIMS, FACTS)


# The claims that take part in a corpus conflict, and some that do not: small samples of them, repeats included,
# still meet conflicts.
IN_CONFLICT = [
    side for conflict in DETECTOR.detect(CLAIMS, FACTS) for side in conflict.sides if isinstance(side, Claim)
]
POOL = list({claim.identity: claim for claim in IN_CONFLICT + CLAIMS[:20]}.values())


@settings(max_examples=50, deadline=None)
@given(st.lists(st.sampled_from(POOL), max_size=12), st.randoms(use_true_random=False))
def test_any_sample_in_any_order_gives_one_answer(claims: list[Claim], shuffle: random.Random) -> None:
    shuffled = list(claims)
    shuffle.shuffle(shuffled)
    assert DETECTOR.detect(shuffled, FACTS) == DETECTOR.detect(claims, FACTS)
