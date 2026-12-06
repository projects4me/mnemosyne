"""visible_source_scope and the readable part of the caller: which Gaia records and fields a caller sees (D-010,
D-011), the cache of `readable`, and failing closed when Gaia is down."""

import pytest

from app.services.access import AccessUnavailable, Caller, CallerResolver
from app.services.source_access import SourceScope, visible_source_scope
from tests.access_fakes import Clock, FakeAiProjects, FakeGateway, member

TOKEN = "caller-token-0123456789"

EVERYTHING = {
    "Issue": frozenset({"subject", "description", "statusId"}),
    "Comment": frozenset({"comment"}),
    "Doc": frozenset({"title"}),
    "Doccontent": frozenset({"plainText"}),
}
AI_ON = FakeAiProjects("p1", "p2")


def caller(*project_ids: str, readable: dict[str, frozenset[str]] | None = None) -> Caller:
    return Caller("u1", "user", frozenset(project_ids), EVERYTHING if readable is None else readable)


def scope_of(who: Caller, ai_projects: FakeAiProjects = AI_ON) -> SourceScope:
    return visible_source_scope(who, ai_projects)


# --- the scope ---


def test_a_member_who_reads_everything_sees_every_source_field_of_their_projects() -> None:
    scope = scope_of(caller("p1"))

    assert scope.units() == {
        ("issue", "subject"),
        ("issue", "description"),
        ("comment", "comment"),
        ("doc", "title"),
        ("doc", "plainText"),
    }
    assert scope.project_ids == {"issue": {"p1"}, "comment": {"p1"}, "doc": {"p1"}}
    assert not scope.empty
    assert scope.allows("issue", "p1", "description")


def test_fields_mnemosyne_does_not_index_are_never_in_the_scope() -> None:
    assert ("issue", "statusId") not in scope_of(caller("p1")).units()


def test_without_doc_get_no_doc_is_seen_not_even_its_body() -> None:
    readable = {name: fields for name, fields in EVERYTHING.items() if name != "Doc"}

    scope = scope_of(caller("p1", readable=readable))

    assert "doc" not in scope.fields
    assert "doc" not in scope.project_ids
    assert not scope.allows("doc", "p1", "plainText")
    assert not scope.allows("doc", "p1", "title")


def test_a_doc_listed_with_no_readable_field_hides_the_body_too() -> None:
    readable = {**EVERYTHING, "Doc": frozenset()}

    scope = scope_of(caller("p1", readable=readable))

    assert "doc" not in scope.fields
    assert not scope.allows("doc", "p1", "plainText")


def test_a_hidden_issue_description_is_not_in_the_scope_while_the_subject_is() -> None:
    readable = {**EVERYTHING, "Issue": frozenset({"subject"})}

    scope = scope_of(caller("p1", readable=readable))

    assert scope.fields["issue"] == {"subject"}
    assert scope.allows("issue", "p1", "subject")
    assert not scope.allows("issue", "p1", "description")


def test_a_delegated_token_scoped_to_docs_sees_docs_only() -> None:
    readable = {"Doc": frozenset({"title"}), "Doccontent": frozenset({"plainText"})}

    scope = scope_of(caller("p1", readable=readable))

    assert scope.units() == {("doc", "title"), ("doc", "plainText")}
    assert not scope.allows("issue", "p1", "subject")
    assert not scope.allows("comment", "p1", "comment")


def test_a_doc_title_without_doccontent_hides_the_body() -> None:
    scope = scope_of(caller("p1", readable={"Doc": frozenset({"title"})}))

    assert scope.units() == {("doc", "title")}


def test_a_member_of_another_project_sees_none_of_this_projects_records() -> None:
    scope = scope_of(caller("p2"))

    assert not scope.allows("issue", "p1", "subject")
    assert scope.allows("issue", "p2", "subject")


def test_a_comment_without_a_known_project_is_not_seen() -> None:
    assert not scope_of(caller("p1")).allows("comment", None, "comment")


def test_a_project_with_ai_off_is_not_in_the_scope() -> None:
    scope = scope_of(caller("p1", "p3"))

    assert scope.project_ids["issue"] == {"p1"}
    assert not scope.allows("issue", "p3", "subject")


def test_a_caller_whose_projects_all_have_ai_off_sees_nothing() -> None:
    scope = scope_of(caller("p3"))

    assert scope.empty
    assert scope.units() == frozenset()
    assert scope.project_ids == {}


def test_the_ai_switches_never_add_a_project_the_caller_is_not_in() -> None:
    class Leaky:
        def ai_enabled_among(self, project_ids: object) -> frozenset[str]:
            return frozenset({"p1", "p2"})

    scope = visible_source_scope(caller("p1"), Leaky())

    assert scope.project_ids["issue"] == {"p1"}


def test_no_readable_answer_from_gaia_means_no_gaia_source_at_all() -> None:
    assert scope_of(caller("p1", readable={})).empty


def test_a_caller_without_projects_sees_nothing() -> None:
    assert scope_of(caller()).empty


def test_resource_names_match_whatever_their_case() -> None:
    scope = scope_of(caller("p1", readable={"issue": frozenset({"subject"})}))

    assert scope.units() == {("issue", "subject")}


def test_field_names_must_match_exactly() -> None:
    assert scope_of(caller("p1", readable={"Issue": frozenset({"Subject"})})).empty


# --- readable through the resolver ---


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def resolver(gateway: FakeGateway, clock: Clock) -> CallerResolver:
    return CallerResolver(gateway, ttl_seconds=30, clock=clock)


async def test_the_resolved_caller_carries_what_introspection_says_is_readable(
    gateway: FakeGateway, resolver: CallerResolver
) -> None:
    gateway.tokens[TOKEN] = member("p1", readable={"Issue": frozenset({"subject"})})

    resolved = await resolver.resolve(TOKEN)

    assert resolved.readable == {"Issue": {"subject"}}


async def test_readable_is_cached_with_the_caller_until_the_ttl_ends(
    gateway: FakeGateway, resolver: CallerResolver, clock: Clock
) -> None:
    gateway.tokens[TOKEN] = member("p1", readable=EVERYTHING)
    await resolver.resolve(TOKEN)

    gateway.tokens[TOKEN] = member("p1", readable={"Issue": frozenset({"subject"})})
    clock.now += 29.9
    assert scope_of(await resolver.resolve(TOKEN)).allows("issue", "p1", "description")

    clock.now += 0.1
    narrowed = scope_of(await resolver.resolve(TOKEN))
    assert not narrowed.allows("issue", "p1", "description")
    assert narrowed.units() == {("issue", "subject")}
    assert len(gateway.introspections) == 2


async def test_gaia_down_once_the_cache_expires_is_unavailable_never_the_old_scope(
    gateway: FakeGateway, resolver: CallerResolver, clock: Clock
) -> None:
    gateway.tokens[TOKEN] = member("p1", readable=EVERYTHING)
    await resolver.resolve(TOKEN)

    gateway.fail_with()
    clock.now += 30

    with pytest.raises(AccessUnavailable):
        await resolver.resolve(TOKEN)
