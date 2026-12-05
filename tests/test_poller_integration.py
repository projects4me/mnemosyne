"""The repository poller against real temporary git repositories and the journal in Postgres."""

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Connection, select

from app.adapters.gaia_gateway import GaiaRepository
from app.adapters.git_subprocess import SubprocessGitGateway
from app.domain.journal import ChangeStatus, FileChange, PollStatus
from app.repositories.journal_store import JournalStore, change_journal, repository_heads
from app.security.secret import Secret
from app.security.secret_box import CredentialDecryptionError
from app.services.poller import RepositoryPoller
from tests.credential_helpers import leaked_fragments, new_secret_value
from tests.git_helpers import Origin, authenticated_server

START = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


class Registry:
    def __init__(self, *repositories: GaiaRepository) -> None:
        self.repositories = list(repositories)

    def list_repositories(self) -> list[GaiaRepository]:
        return list(self.repositories)


class Credentials:
    def __init__(self, secrets: dict[str, Secret] | None = None, broken: frozenset[str] = frozenset()) -> None:
        self.secrets = secrets or {}
        self.broken = broken

    def get(self, repository_id: str) -> Secret | None:
        if repository_id in self.broken:
            raise CredentialDecryptionError(f"cannot open the credential of {repository_id}")
        return self.secrets.get(repository_id)


def repository(repository_id: str, url: str | None, base_branch: str | None = "main") -> GaiaRepository:
    return GaiaRepository(repository_id, "w1", "p1", url, base_branch)


@pytest.fixture
def origin(tmp_path: Path) -> Origin:
    origin = Origin(tmp_path / "origin")
    origin.write("README.md", "hello\n")
    origin.write("docs/a.md", "a\n")
    origin.write("docs/b.md", "a file long enough to be recognised when it is renamed\n")
    origin.commit("first")
    return origin


@pytest.fixture
def poller(tmp_path: Path) -> RepositoryPoller:
    return RepositoryPoller(SubprocessGitGateway(tmp_path / "data"), Clock())


@pytest.fixture
def journal(db_connection: Connection) -> JournalStore:
    return JournalStore(db_connection)


def test_first_sight_records_the_head_and_requests_a_full_build(
    poller: RepositoryPoller, journal: JournalStore, origin: Origin
) -> None:
    report = poller.run(Registry(repository("r1", origin.url)), Credentials(), journal)

    assert report.with_status(PollStatus.FIRST_SEEN) == ("r1",)
    recorded = journal.head_of("r1")
    assert recorded is not None
    assert recorded.head_commit == origin.head()
    assert recorded.full_build_requested
    assert journal.entries("r1") == []


def test_add_modify_delete_and_rename_are_journaled(
    poller: RepositoryPoller, journal: JournalStore, origin: Origin
) -> None:
    registry = Registry(repository("r1", origin.url))
    first = origin.head()
    poller.run(registry, Credentials(), journal)
    origin.write("new.txt", "new\n")
    origin.write("README.md", "hello again\n")
    origin.remove("docs/a.md")
    origin.move("docs/b.md", "docs/c.md")
    second = origin.commit("second")

    report = poller.run(registry, Credentials(), journal)

    assert report.outcomes[0].status is PollStatus.CHANGED
    assert report.outcomes[0].changes == 4
    entries = journal.entries("r1")
    assert sorted((entry.change for entry in entries), key=lambda change: change.path) == [
        FileChange(ChangeStatus.MODIFIED, "README.md"),
        FileChange(ChangeStatus.DELETED, "docs/a.md"),
        FileChange(ChangeStatus.RENAMED, "docs/c.md", "docs/b.md"),
        FileChange(ChangeStatus.ADDED, "new.txt"),
    ]
    assert {(entry.from_commit, entry.to_commit, entry.consumed_by_build) for entry in entries} == {
        (first, second, None)
    }
    recorded = journal.head_of("r1")
    assert recorded is not None
    assert recorded.head_commit == second
    # Still requested from the first sight: only a build clears it.
    assert recorded.full_build_requested


def test_two_polls_without_a_change_journal_nothing(
    poller: RepositoryPoller, journal: JournalStore, origin: Origin, db_connection: Connection
) -> None:
    registry = Registry(repository("r1", origin.url))
    poller.run(registry, Credentials(), journal)
    poller.run(registry, Credentials(), journal)

    report = poller.run(registry, Credentials(), journal)

    assert report.with_status(PollStatus.UNCHANGED) == ("r1",)
    assert db_connection.execute(select(change_journal)).all() == []


def test_a_force_push_requests_a_full_build_instead_of_a_diff(
    poller: RepositoryPoller, journal: JournalStore, origin: Origin, db_connection: Connection
) -> None:
    registry = Registry(repository("r1", origin.url))
    poller.run(registry, Credentials(), journal)
    db_connection.execute(repository_heads.update().values(full_build_requested=False))
    origin.write("second.txt", "2\n")
    origin.commit("second")
    poller.run(registry, Credentials(), journal)
    pending = journal.entries("r1")
    rewritten = origin.rewrite_last_commit()

    report = poller.run(registry, Credentials(), journal)

    assert report.with_status(PollStatus.REWRITTEN) == ("r1",)
    recorded = journal.head_of("r1")
    assert recorded is not None
    assert recorded.head_commit == rewritten
    assert recorded.full_build_requested
    assert journal.entries("r1") == pending


def test_a_failing_repository_is_recorded_and_the_others_are_still_polled(
    poller: RepositoryPoller, journal: JournalStore, origin: Origin, tmp_path: Path
) -> None:
    registry = Registry(
        repository("r-gone", (tmp_path / "missing").as_uri()),
        repository("r-no-url", None),
        repository("r-no-branch", origin.url, None),
        repository("r-broken-key", origin.url),
        repository("r-ok", origin.url),
    )

    report = poller.run(registry, Credentials(broken=frozenset({"r-broken-key"})), journal)

    assert report.with_status(PollStatus.FIRST_SEEN) == ("r-ok",)
    assert report.with_status(PollStatus.FAILED) == ("r-gone", "r-no-url", "r-no-branch", "r-broken-key")
    gone = journal.last_failure("r-gone")
    assert gone is not None
    assert "git fetch failed" in gone.error
    assert journal.head_of("r-gone") is None
    no_url = journal.last_failure("r-no-url")
    assert no_url is not None
    assert no_url.error == "The repository has no URL in Gaia"
    broken = journal.last_failure("r-broken-key")
    assert broken is not None
    assert broken.error == "The repository credential could not be read (CredentialDecryptionError)"
    assert journal.last_failure("r-ok") is None


def test_a_failure_keeps_the_last_head_and_the_next_success_clears_it(
    journal: JournalStore, origin: Origin, tmp_path: Path
) -> None:
    poller = RepositoryPoller(SubprocessGitGateway(tmp_path / "data"), Clock())
    poller.run(Registry(repository("r1", origin.url)), Credentials(), journal)
    head = origin.head()

    poller.run(Registry(repository("r1", origin.url, "release")), Credentials(), journal)

    recorded = journal.head_of("r1")
    assert recorded is not None
    assert recorded.head_commit == head
    assert journal.last_failure("r1") is not None

    poller.run(Registry(repository("r1", origin.url)), Credentials(), journal)

    assert journal.last_failure("r1") is None


def test_a_credentialed_poll_keeps_the_secret_out_of_the_journal_logs_and_errors(
    poller: RepositoryPoller,
    journal: JournalStore,
    origin: Origin,
    db_connection: Connection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    value = new_secret_value()
    wrong = new_secret_value()

    with authenticated_server(origin, "x-access-token", value) as (url, _seen):
        registry = Registry(repository("r-private", url), repository("r-wrong", url))
        credentials = Credentials({"r-private": Secret(value), "r-wrong": Secret(wrong)})
        poller.run(registry, credentials, journal)
        origin_head = origin.head()
        report = poller.run(registry, credentials, journal)

    assert report.with_status(PollStatus.UNCHANGED) == ("r-private",)
    assert report.with_status(PollStatus.FAILED) == ("r-wrong",)
    recorded = journal.head_of("r-private")
    assert recorded is not None
    assert recorded.head_commit == origin_head
    rows = [repr(row) for row in db_connection.execute(select(repository_heads)).all()]
    rows += [repr(row) for row in db_connection.execute(select(change_journal)).all()]
    errors = [outcome.error or "" for outcome in report.outcomes]
    for secret in (value, wrong):
        assert leaked_fragments(secret, [*rows, *errors, caplog.text]) == []
