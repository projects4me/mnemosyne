"""Candidate rules from suggestion outcomes (D-014): support, contradictions, examples, order independence."""

import inspect
import random

from hypothesis import given
from hypothesis import strategies as st

from app.domain.feedback import Feedback, Mode, Outcome
from app.learn import miner
from app.learn.miner import MAX_QUOTE_CHARS, mine, quote


def edited(sid: str, suggested: str, kept: str, project: str = "p1", doc: str = "d1") -> Feedback:
    return Feedback(sid, project, doc, Mode.REVIEW, Outcome.EDITED, True, suggested, kept)


def accepted(sid: str, text: str, project: str = "p1") -> Feedback:
    return Feedback(sid, project, "d1", Mode.ASK, Outcome.ACCEPTED, True, text, text)


def rejected(sid: str, text: str, project: str = "p1") -> Feedback:
    return Feedback(sid, project, "d1", Mode.ASK, Outcome.REJECTED, False, text, "")


def renames(count: int, project: str = "p1", start: int = 0) -> list[Feedback]:
    return [
        edited(f"s{start + n}", f"| `isDeleted` | boolean | {n}", f"| `deleted` | boolean | {n}", project, f"d{n}")
        for n in range(count)
    ]


def test_below_the_minimum_support_there_is_no_rule() -> None:
    assert mine(renames(2), min_support=3) == []


def test_at_the_minimum_support_the_substitution_is_a_rule_with_examples() -> None:
    (rule,) = mine(renames(4), min_support=3)

    assert (rule.project_id, rule.source, rule.target, rule.support, rule.contradictions) == (
        "p1",
        "isDeleted",
        "deleted",
        4,
        0,
    )
    assert [example.suggestion_id for example in rule.examples] == ["s0", "s1", "s2"]
    assert rule.examples[0].doc_id == "d0"
    assert rule.examples[0].suggested == "| `isDeleted` | boolean | 0"
    assert rule.examples[0].kept == "| `deleted` | boolean | 0"


def test_support_counts_distinct_suggestions_not_occurrences() -> None:
    many = [edited("s1", "isDeleted isDeleted isDeleted", "deleted deleted deleted")]

    assert mine(many + renames(1, start=5), min_support=2)[0].support == 2
    assert mine(many, min_support=2) == []


def test_a_suggestion_id_sent_twice_counts_once() -> None:
    assert mine(renames(2) + renames(2), min_support=3) == []


def test_rejected_outcomes_count_toward_neither_support_nor_contradictions() -> None:
    outcomes = renames(3) + [rejected(f"r{n}", "| `isDeleted` |") for n in range(5)]

    (rule,) = mine(outcomes, min_support=3)

    assert (rule.support, rule.contradictions) == (3, 0)
    assert mine([rejected(f"r{n}", "isDeleted") for n in range(5)], min_support=1) == []


def test_an_accepted_suggestion_that_kept_the_old_name_is_a_contradiction() -> None:
    outcomes = [*renames(3), accepted("a1", "| `isDeleted` | boolean |"), accepted("a2", "| `deleted` |")]

    (rule,) = mine(outcomes, min_support=3)

    assert (rule.support, rule.contradictions) == (3, 1)


def test_an_edit_that_left_the_old_name_or_changed_it_back_is_a_contradiction() -> None:
    outcomes = [
        *renames(3),
        edited("e1", "`isDeleted` and the name", "`isDeleted` and the title"),
        edited("e2", "`deleted` flag", "`isDeleted` flag"),
        edited("e3", "the name", "the title"),
    ]

    rules = {(rule.source, rule.target): rule for rule in mine(outcomes, min_support=3)}

    assert rules[("isDeleted", "deleted")].contradictions == 2
    assert rules[("isDeleted", "deleted")].support == 3


def test_a_supporting_edit_is_not_also_a_contradiction() -> None:
    outcomes = [*renames(2), edited("s9", "isDeleted, isDeleted", "deleted, isDeleted")]

    (rule,) = mine(outcomes, min_support=3)

    assert (rule.support, rule.contradictions) == (3, 0)


def test_rules_are_per_project_and_highest_support_first() -> None:
    outcomes = [
        *renames(3, project="p1"),
        *renames(2, project="p2", start=10),
        *[edited(f"c{n}", f"createdBy {n}", f"createdUser {n}", project="p2") for n in range(4)],
    ]

    rules = mine(outcomes, min_support=3)

    assert [(rule.project_id, rule.source, rule.support) for rule in rules] == [
        ("p2", "createdBy", 4),
        ("p1", "isDeleted", 3),
    ]


def test_examples_are_capped() -> None:
    (rule,) = mine(renames(4), min_support=3, max_examples=1)

    assert len(rule.examples) == 1


def test_a_quote_is_the_changed_line_cut_around_the_change() -> None:
    text = "first line\n" + "x " * 200 + "isDeleted " + "y " * 200 + "\nlast"
    offset = text.index("isDeleted")

    cut = quote(text, offset)

    assert "isDeleted" in cut and len(cut) <= MAX_QUOTE_CHARS and "\n" not in cut
    assert quote("only line isDeleted", 10) == "only line isDeleted"
    assert quote("a\nb isDeleted\nc", 4) == "b isDeleted"


def test_there_is_no_promotion_path() -> None:
    """Candidate rules are hints: the miner neither builds conventions or facts nor knows of them."""
    source = inspect.getsource(miner)

    assert "app.domain.conventions" not in source and "app.domain.facts" not in source
    assert not any("promot" in name.lower() for name in dir(miner))


WORDS = ["isDeleted", "deleted", "createdBy", "createdUser", "name", "title"]


def _outcome(sid: int, outcome: Outcome, before: list[str], after: list[str], project: str) -> Feedback:
    suggested = " ".join(before)
    kept = {Outcome.ACCEPTED: suggested, Outcome.REJECTED: ""}.get(outcome, " ".join(after))
    if outcome is Outcome.EDITED and kept == suggested:
        kept += " changed"
    return Feedback(f"s{sid}", project, f"d{sid % 3}", Mode.REVIEW, outcome, True, suggested, kept)


outcomes_strategy = st.lists(
    st.builds(
        _outcome,
        st.integers(0, 30),
        st.sampled_from(list(Outcome)),
        st.lists(st.sampled_from(WORDS), min_size=1, max_size=4),
        st.lists(st.sampled_from(WORDS), min_size=1, max_size=4),
        st.sampled_from(["p1", "p2"]),
    ),
    max_size=25,
    unique_by=lambda item: (item.project_id, item.suggestion_id),
)


@given(outcomes_strategy, st.randoms(use_true_random=False))
def test_the_rules_do_not_depend_on_the_order_of_the_outcomes(outcomes: list[Feedback], rng: random.Random) -> None:
    shuffled = list(outcomes)
    rng.shuffle(shuffled)

    assert mine(shuffled, min_support=1) == mine(outcomes, min_support=1)


def test_expired_outcomes_are_ignored() -> None:
    expired = [
        Feedback(f"x{n}", "p1", "d1", Mode.PROACTIVE, Outcome.EXPIRED, True, "| `isDeleted` |", "") for n in range(5)
    ]

    (rule,) = mine(renames(3) + expired, min_support=3)

    assert (rule.support, rule.contradictions) == (3, 0)
    assert mine(expired, min_support=1) == []
