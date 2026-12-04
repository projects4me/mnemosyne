"""The fact store against Postgres: atomic replace, repository scoping, constraints under concurrency."""

import threading
from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, Engine, func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.domain.conventions import Convention, ConventionException
from app.domain.facts import Evidence, Fact, Kind
from app.repositories.fact_store import BuildKind, FactStore, SourceFile
from app.repositories.fact_tables import facts

PATH = "app/metadata/model/Workspace.php"


def evidence(repository: str = "repo-a", path: str = PATH, start: int = 5) -> Evidence:
    return Evidence(repository=repository, commit="c1", path=path, line_start=start, line_end=start + 2)


def fact(subject: str = "model:Workspace", repository: str = "repo-a", path: str = PATH, field: str = "id") -> Fact:
    return Fact(
        subject=subject,
        predicate="has_field",
        value={"field": field},
        kind=Kind.MODEL,
        evidence=(evidence(repository, path),),
    )


def source(repository: str = "repo-a", path: str = PATH, content_hash: str = "h1") -> SourceFile:
    return SourceFile(repository, path, "c1", content_hash, "php")


def convention(repository: str = "repo-a", total: int = 3) -> Convention:
    return Convention(
        subject="convention:field_role.soft_delete",
        repository=repository,
        value={"field": "deleted"},
        support=2,
        total=total,
        exceptions=(ConventionException("model:Activity", {"field": None}, (evidence(repository),)),),
        evidence=(evidence(repository),),
    )


def count(connection: Connection) -> int:
    return int(connection.execute(select(func.count()).select_from(facts)).scalar_one())


@pytest.fixture
def store(db_connection: Connection) -> FactStore:
    return FactStore(db_connection)


def test_replace_swaps_the_facts_of_one_file_only(store: FactStore) -> None:
    other = "app/metadata/model/Project.php"
    store.replace_file_facts(source(), [fact(field="id"), fact(field="name")])
    store.replace_file_facts(source(path=other), [fact("model:Project", path=other)])

    store.replace_file_facts(source(content_hash="h2"), [fact(field="title")])

    values = [item.value for item in store.facts_about("model:Workspace", ["repo-a"])]
    assert values == [{"field": "title"}]
    assert len(store.facts_about("model:Project", ["repo-a"])) == 1
    assert store.file_hashes("repo-a") == {PATH: "h2", other: "h1"}


def test_a_failure_mid_replace_leaves_the_old_facts(store: FactStore, db_connection: Connection) -> None:
    store.replace_file_facts(source(), [fact(field="old")])
    # A value that Postgres rejects as JSON makes the insert fail after the delete ran.
    bad = fact(field="bad")
    object.__setattr__(bad, "value", {"field": "a\x00b"})
    with pytest.raises(DBAPIError):
        store.replace_file_facts(source(content_hash="h2"), [fact(field="new"), bad])

    assert [item.value for item in store.facts_about("model:Workspace", ["repo-a"])] == [{"field": "old"}]
    assert store.file_hashes("repo-a") == {PATH: "h1"}
    assert db_connection.execute(text("SELECT 1")).scalar_one() == 1


def test_a_fact_without_evidence_in_the_file_is_rejected(store: FactStore) -> None:
    with pytest.raises(ValueError, match="no evidence"):
        store.replace_file_facts(source(path="other.php"), [fact()])


def test_a_blank_repository_id_is_rejected(store: FactStore) -> None:
    with pytest.raises(ValueError):
        store.replace_file_facts(source(repository=" "), [])


def test_queries_never_return_other_repositories(store: FactStore) -> None:
    store.replace_file_facts(source("repo-a"), [fact(repository="repo-a")])
    store.replace_file_facts(source("repo-b"), [fact(repository="repo-b")])
    store.replace_conventions("repo-a", [convention("repo-a")])
    store.replace_conventions("repo-b", [convention("repo-b")])

    assert {e.repository for f in store.facts_about("model:Workspace", ["repo-a"]) for e in f.evidence} == {"repo-a"}
    assert store.facts_about("model:Workspace", []) == []
    assert store.facts_about("model:Workspace", ["repo-c"]) == []
    assert [c.repository for c in store.conventions_of(["repo-b"])] == ["repo-b"]
    assert store.conventions_of([]) == []


def test_subject_lookup_ignores_case(store: FactStore) -> None:
    store.replace_file_facts(source(), [fact()])

    assert len(store.facts_about("MODEL:workspace", ["repo-a"])) == 1


def test_one_fact_in_two_files_comes_back_with_both_evidence(store: FactStore) -> None:
    second = "app/metadata/model/Base.php"
    shared = Fact("model:Workspace", "has_field", {"field": "id"}, Kind.MODEL, (evidence(), evidence(path=second)))
    store.replace_file_facts(source(), [shared])
    store.replace_file_facts(source(path=second), [shared])

    found = store.facts_about("model:Workspace", ["repo-a"])

    assert len(found) == 1
    assert {item.path for item in found[0].evidence} == {PATH, second}
    assert found[0].identity == shared.identity


def test_delete_file_removes_its_facts(store: FactStore) -> None:
    store.replace_file_facts(source(), [fact()])

    assert store.delete_file("repo-a", PATH) is True
    assert store.delete_file("repo-a", PATH) is False
    assert store.facts_about("model:Workspace", ["repo-a"]) == []


def test_replacing_conventions_round_trips_and_swaps(store: FactStore) -> None:
    store.replace_conventions("repo-a", [convention()])
    assert store.conventions_of(["repo-a"]) == [convention()]

    store.replace_conventions("repo-a", [])
    assert store.conventions_of(["repo-a"]) == []


def test_conventions_of_another_repository_are_rejected(store: FactStore) -> None:
    with pytest.raises(ValueError, match="belongs to the repository"):
        store.replace_conventions("repo-a", [convention("repo-b")])


def test_latest_successful_build_per_repository(store: FactStore) -> None:
    first = store.start_build("repo-a", BuildKind.FULL, None, "c1")
    store.finish_build(first)
    second = store.start_build("repo-a", BuildKind.INCREMENTAL, "c1", "c2")
    store.finish_build(second)
    failed = store.start_build("repo-a", BuildKind.INCREMENTAL, "c2", "c3")
    store.finish_build(failed, "boom")
    store.start_build("repo-b", BuildKind.FULL, None, "d1")

    latest = store.latest_successful_builds(["repo-a", "repo-b"])

    assert set(latest) == {"repo-a"}
    assert latest["repo-a"].id == second
    assert latest["repo-a"].to_commit == "c2"
    assert store.latest_successful_builds([]) == {}
    with pytest.raises(ValueError, match="not a running build"):
        store.finish_build(first)


@pytest.fixture
def clean_engine(migrated_engine: Engine) -> Iterator[Engine]:
    yield migrated_engine
    with migrated_engine.begin() as connection:
        connection.execute(text("TRUNCATE source_files CASCADE"))


def test_two_concurrent_replaces_of_one_file_keep_the_constraints(clean_engine: Engine) -> None:
    errors: list[Exception] = []
    barrier = threading.Barrier(2)

    def replace(field: str) -> None:
        try:
            with clean_engine.begin() as connection:
                barrier.wait(timeout=10)
                FactStore(connection).replace_file_facts(source(), [fact(field=field)])
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=replace, args=(name,)) for name in ("one", "two")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    with clean_engine.connect() as connection:
        found = FactStore(connection).facts_about("model:Workspace", ["repo-a"])
        files = connection.execute(text("SELECT count(*) FROM source_files")).scalar_one()
    assert files == 1
    assert len(found) == 1


def test_the_unique_constraints_hold(db_connection: Connection) -> None:
    db_connection.execute(
        text(
            "INSERT INTO source_files (repository_id, path, commit, content_hash, parser)"
            " VALUES ('r', 'p', 'c', 'h', 'x')"
        )
    )
    with pytest.raises(IntegrityError):
        db_connection.execute(
            text(
                "INSERT INTO source_files (repository_id, path, commit, content_hash, parser)"
                " VALUES ('r', 'p', 'c2', 'h2', 'x')"
            )
        )
