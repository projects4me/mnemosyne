"""Git, the one external system behind the change journal: the interface the services depend on.

SubprocessGitGateway (app/adapters/git_subprocess.py) is the implementation.
"""

from collections.abc import Sequence
from typing import Protocol

from app.domain.journal import FileChange
from app.security.secret import Secret


class GitError(Exception):
    """A git command failed; the message never carries a secret."""


class GitGateway(Protocol):
    """What the services need from git; SubprocessGitGateway is the implementation."""

    def fetch(self, repository_id: str, url: str, branch: str, secret: Secret | None) -> str:
        """Updates the repository's mirror of `branch` from `url`; returns the branch's head commit."""
        ...

    def is_ancestor(self, repository_id: str, ancestor: str, commit: str) -> bool:
        """True when `ancestor` is in `commit`'s history; False also when the mirror no longer has `ancestor`."""
        ...

    def diff(self, repository_id: str, from_commit: str, to_commit: str) -> list[FileChange]: ...

    def show(self, repository_id: str, commit: str, path: str) -> bytes:
        """The content of `path` at `commit`."""
        ...

    def read_files(self, repository_id: str, commit: str, paths: Sequence[str]) -> dict[str, bytes]:
        """The content of each of `paths` at `commit`, by path."""
        ...

    def list_files(self, repository_id: str, commit: str) -> list[str]:
        """Every file path in the tree of `commit`, sorted."""
        ...
