"""Use case: poll every registered repository's base branch and journal what changed since the last poll (D-006).

Per repository: fetch the base branch; on first sight record its head and request a full build; on a new head that
descends from the recorded one, journal the diff between them; on a head that does not (a force push or rewritten
history), request a full build instead. A repository whose poll fails is recorded as failed and the others are
still polled.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Protocol

from app.adapters.gaia_gateway import GaiaRepository
from app.adapters.git_gateway import GitError, GitGateway
from app.domain.journal import FileChange, PollOutcome, PollReport, PollStatus, RecordedHead
from app.security.secret import Secret
from app.security.secret_box import CredentialDecryptionError, CredentialKeyError
from app.services.registry_sync import utc_now

logger = logging.getLogger(__name__)


class RepositorySource(Protocol):
    """The registered repositories; RegistryStore is the Postgres implementation."""

    def list_repositories(self) -> list[GaiaRepository]: ...


class CredentialSource(Protocol):
    """The repositories' secrets; CredentialStore is the Postgres implementation."""

    def get(self, repository_id: str) -> Secret | None: ...


class Journal(Protocol):
    """Where polls and changes are recorded; JournalStore is the Postgres implementation."""

    def head_of(self, repository_id: str) -> RecordedHead | None: ...

    def record_head(
        self, repository_id: str, head_commit: str, polled_at: datetime, request_full_build: bool
    ) -> None: ...

    def record_failure(self, repository_id: str, error: str, failed_at: datetime) -> None: ...

    def append(
        self,
        repository_id: str,
        from_commit: str,
        to_commit: str,
        changes: Sequence[FileChange],
        detected_at: datetime,
    ) -> None: ...


class PollFailed(Exception):
    """One repository could not be polled; the message is safe to store and log."""


class RepositoryPoller:
    """Polls the repositories and writes the journal; the caller owns the transaction the stores work in."""

    def __init__(self, git: GitGateway, clock: Callable[[], datetime] = utc_now) -> None:
        self._git = git
        self._clock = clock

    def run(self, repositories: RepositorySource, credentials: CredentialSource, journal: Journal) -> PollReport:
        outcomes = []
        for repository in repositories.list_repositories():
            try:
                outcome = self._poll(repository, credentials, journal)
            except PollFailed as failure:
                journal.record_failure(repository.id, str(failure), self._clock())
                outcome = PollOutcome(repository.id, PollStatus.FAILED, error=str(failure))
                logger.warning("Polling repository %s failed: %s", repository.id, failure)
            else:
                logger.info(
                    "Polled repository %s: %s at %s, %d change(s) journaled",
                    repository.id,
                    outcome.status.value,
                    outcome.head_commit,
                    outcome.changes,
                )
            outcomes.append(outcome)
        return PollReport(tuple(outcomes))

    def _poll(self, repository: GaiaRepository, credentials: CredentialSource, journal: Journal) -> PollOutcome:
        if not repository.url:
            raise PollFailed("The repository has no URL in Gaia")
        if not repository.base_branch:
            raise PollFailed("The repository has no base branch in Gaia")
        secret = self._secret(repository.id, credentials)
        try:
            head = self._git.fetch(repository.id, repository.url, repository.base_branch, secret)
            recorded = journal.head_of(repository.id)
            now = self._clock()
            if recorded is None:
                journal.record_head(repository.id, head, now, request_full_build=True)
                return PollOutcome(repository.id, PollStatus.FIRST_SEEN, head)
            if recorded.head_commit == head:
                journal.record_head(repository.id, head, now, request_full_build=False)
                return PollOutcome(repository.id, PollStatus.UNCHANGED, head)
            if not self._git.is_ancestor(repository.id, recorded.head_commit, head):
                journal.record_head(repository.id, head, now, request_full_build=True)
                return PollOutcome(repository.id, PollStatus.REWRITTEN, head)
            changes = self._git.diff(repository.id, recorded.head_commit, head)
        except GitError as error:
            raise PollFailed(str(error)) from None
        journal.append(repository.id, recorded.head_commit, head, changes, now)
        journal.record_head(repository.id, head, now, request_full_build=False)
        return PollOutcome(repository.id, PollStatus.CHANGED, head, len(changes))

    @staticmethod
    def _secret(repository_id: str, credentials: CredentialSource) -> Secret | None:
        try:
            return credentials.get(repository_id)
        except (CredentialKeyError, CredentialDecryptionError) as error:
            # The class name is enough to act on (rotate or restore a key); the message is not needed here.
            raise PollFailed(f"The repository credential could not be read ({type(error).__name__})") from None
