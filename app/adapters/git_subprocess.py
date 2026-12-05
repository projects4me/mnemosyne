"""Git through the `git` binary: a bare mirror per repository (the GitGateway implementation).

Every call runs `git` with an argv list (never a shell). A repository secret reaches git only through the
GIT_ASKPASS helper, which reads it from the environment of that one git process: never from the URL, the argv,
the logs or an error message.
"""

import hashlib
import logging
import os
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app.adapters.git_gateway import GitError
from app.domain.journal import ChangeStatus, FileChange
from app.security.secret import MASK, Secret

logger = logging.getLogger(__name__)

# The askpass helper answers git's username prompt with USERNAME_VARIABLE and any other prompt with
# PASSWORD_VARIABLE; both are set only in the environment of the git process that needs them.
USERNAME_VARIABLE = "MNEMOSYNE_GIT_USERNAME"
PASSWORD_VARIABLE = "MNEMOSYNE_GIT_PASSWORD"
# Hosts accept any non-empty username with a token; a username in the URL takes precedence (git does not ask).
TOKEN_USERNAME = "x-access-token"
ASKPASS_SCRIPT = f"""#!/bin/sh
case "$1" in
  Username*) printf '%s\\n' "${USERNAME_VARIABLE}" ;;
  *) printf '%s\\n' "${PASSWORD_VARIABLE}" ;;
esac
"""
# Transports git may use; `ext::` (runs a command) and the others are refused.
ALLOWED_PROTOCOLS = "file:git:http:https:ssh"
# Settings (and the database URL) of this service are never passed on to git.
WITHHELD_VARIABLES = ("MNEMOSYNE_", "DATABASE_URL")
COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
ERROR_LIMIT = 500

Runner = Callable[..., "subprocess.CompletedProcess[bytes]"]


class SubprocessGitGateway:
    """Keeps one bare mirror per repository under `data_dir/mirrors`."""

    def __init__(
        self,
        data_dir: Path,
        timeout_seconds: float = 300.0,
        git: str = "git",
        runner: Runner = subprocess.run,
    ) -> None:
        self._mirrors = data_dir / "mirrors"
        self._askpass = data_dir / "git-askpass.sh"
        self._timeout = timeout_seconds
        self._git = git
        self._runner = runner
        self._mirrors.mkdir(parents=True, exist_ok=True)
        self._write_askpass()

    def fetch(self, repository_id: str, url: str, branch: str, secret: Secret | None) -> str:
        _require_url(url)
        self._require_branch(branch)
        mirror = self._mirror(repository_id)
        if not _is_mirror(mirror):
            self._run(["init", "--bare", "--quiet", str(mirror)], what="init")
        ref = f"refs/heads/{branch}"
        self._run(
            [
                *("--git-dir", str(mirror), "-c", "credential.helper="),
                *("fetch", "--quiet", "--no-tags", "--force", "--", url, f"+{ref}:{ref}"),
            ],
            what="fetch",
            secret=secret,
        )
        head = self._run(
            ["--git-dir", str(mirror), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], "rev-parse"
        )
        return head.stdout.decode().strip()

    def is_ancestor(self, repository_id: str, ancestor: str, commit: str) -> bool:
        mirror = str(self._existing_mirror(repository_id))
        _require_commit(ancestor)
        _require_commit(commit)
        present = self._run(["--git-dir", mirror, "cat-file", "-e", f"{ancestor}^{{commit}}"], "cat-file", check=False)
        if present.returncode != 0:
            return False
        result = self._run(["--git-dir", mirror, "merge-base", "--is-ancestor", ancestor, commit], "merge-base", False)
        if result.returncode in (0, 1):
            return result.returncode == 0
        raise GitError(f"git merge-base failed: {_tail(result.stderr)}")

    def diff(self, repository_id: str, from_commit: str, to_commit: str) -> list[FileChange]:
        mirror = str(self._existing_mirror(repository_id))
        _require_commit(from_commit)
        _require_commit(to_commit)
        result = self._run(
            [
                *("--git-dir", mirror, "diff", "--name-status", "-z", "-M"),
                *("--no-color", "--no-ext-diff", "--no-textconv", from_commit, to_commit),
            ],
            "diff",
        )
        return parse_name_status(result.stdout)

    def show(self, repository_id: str, commit: str, path: str) -> bytes:
        mirror = str(self._existing_mirror(repository_id))
        _require_commit(commit)
        return self._run(["--git-dir", mirror, "cat-file", "blob", f"{commit}:{path}"], "cat-file").stdout

    def read_files(self, repository_id: str, commit: str, paths: Sequence[str]) -> dict[str, bytes]:
        """The contents of `paths` at `commit` from one `git cat-file --batch`; a path git cannot take on a request
        line (one with a newline) is read on its own."""
        mirror = str(self._existing_mirror(repository_id))
        _require_commit(commit)
        batched = [path for path in dict.fromkeys(paths) if "\n" not in path and "\r" not in path]
        contents: dict[str, bytes] = {}
        if batched:
            request = "".join(f"{commit}:{path}\n" for path in batched).encode()
            result = self._run(["--git-dir", mirror, "cat-file", "--batch"], "cat-file", stdin=request)
            contents.update(parse_batch(result.stdout, batched))
        for path in paths:
            if path not in contents:
                contents[path] = self.show(repository_id, commit, path)
        return contents

    def list_files(self, repository_id: str, commit: str) -> list[str]:
        mirror = str(self._existing_mirror(repository_id))
        _require_commit(commit)
        result = self._run(
            ["--git-dir", mirror, "ls-tree", "-r", "-z", "--name-only", "--full-tree", commit], "ls-tree"
        )
        return sorted(path for path in _decode_paths(result.stdout).split("\0") if path)

    def _mirror(self, repository_id: str) -> Path:
        if not repository_id.strip():
            raise GitError("A repository id is required")
        # Hashed, so any Gaia id makes a safe directory name.
        return self._mirrors / f"{hashlib.sha256(repository_id.encode()).hexdigest()}.git"

    def _existing_mirror(self, repository_id: str) -> Path:
        mirror = self._mirror(repository_id)
        if not _is_mirror(mirror):
            raise GitError(f"Repository {repository_id} has not been fetched yet")
        return mirror

    def _require_branch(self, branch: str) -> None:
        if not branch or branch.startswith("-"):
            raise GitError(f"{branch!r} is not a valid branch name")
        result = self._run(["check-ref-format", f"refs/heads/{branch}"], "check-ref-format", check=False)
        if result.returncode != 0:
            raise GitError(f"{branch!r} is not a valid branch name")

    def _write_askpass(self) -> None:
        if not self._askpass.exists() or self._askpass.read_text() != ASKPASS_SCRIPT:
            self._askpass.write_text(ASKPASS_SCRIPT)
        self._askpass.chmod(0o700)

    def _environment(self, secret: Secret | None) -> dict[str, str]:
        environment = {key: value for key, value in os.environ.items() if not key.startswith(WITHHELD_VARIABLES)}
        environment.update(
            {
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_ALLOW_PROTOCOL": ALLOWED_PROTOCOLS,
                "GIT_CONFIG_NOSYSTEM": "1",
                "LC_ALL": "C",
            }
        )
        environment.pop("GIT_ASKPASS", None)
        environment.pop("SSH_ASKPASS", None)
        if secret is not None:
            environment["GIT_ASKPASS"] = str(self._askpass)
            environment[USERNAME_VARIABLE] = TOKEN_USERNAME
            environment[PASSWORD_VARIABLE] = secret.reveal()
        return environment

    def _run(
        self,
        args: Sequence[str],
        what: str,
        check: bool = True,
        secret: Secret | None = None,
        stdin: bytes | None = None,
    ) -> "subprocess.CompletedProcess[bytes]":
        options: Mapping[str, Any] = {
            "capture_output": True,
            "env": self._environment(secret),
            "timeout": self._timeout,
            "check": False,
            **({"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}),
        }
        try:
            result = self._runner([self._git, *args], **options)
        except subprocess.TimeoutExpired:
            raise GitError(f"git {what} timed out after {self._timeout:g} seconds") from None
        except OSError as error:
            raise GitError(f"git {what} could not run: {error.strerror}") from None
        if check and result.returncode != 0:
            message = f"git {what} failed: {_tail(result.stderr, secret)}"
            logger.warning(message)
            raise GitError(message)
        return result


def parse_name_status(output: bytes) -> list[FileChange]:
    """Parses `git diff --name-status -z -M`: a status token, then one path (two for a rename or copy)."""
    tokens = _decode_paths(output).split("\0")
    if tokens and tokens[-1] == "":
        tokens.pop()
    try:
        return _parse_tokens(tokens)
    except IndexError:
        raise GitError("git diff returned output that could not be parsed") from None


def parse_batch(output: bytes, paths: Sequence[str]) -> dict[str, bytes]:
    """Parses `git cat-file --batch` output for `paths`, asked in that order: per object a `<id> <type> <size>`
    line, the content and a newline; `<request> missing` when the path is not in the commit."""
    contents: dict[str, bytes] = {}
    position = 0
    for path in paths:
        end = output.find(b"\n", position)
        if end < 0:
            raise GitError("git cat-file returned output that could not be parsed")
        header = output[position:end].split(b" ")
        position = end + 1
        if len(header) != 3 or header[1] != b"blob" or not header[2].isdigit():
            raise GitError(f"{path!r} is not a file in the commit")
        size = int(header[2])
        if len(output) < position + size + 1:
            raise GitError("git cat-file returned output that could not be parsed")
        contents[path] = output[position : position + size]
        position += size + 1
    return contents


def _parse_tokens(tokens: list[str]) -> list[FileChange]:
    changes: list[FileChange] = []
    index = 0
    while index < len(tokens):
        code = tokens[index][:1]
        if code in ("R", "C"):
            old_path, path = tokens[index + 1], tokens[index + 2]
            index += 3
            # A copy leaves its source in place: only the new path changed.
            changes.append(
                FileChange(ChangeStatus.RENAMED, path, old_path)
                if code == "R"
                else FileChange(ChangeStatus.ADDED, path)
            )
            continue
        path = tokens[index + 1]
        index += 2
        if code == "A":
            changes.append(FileChange(ChangeStatus.ADDED, path))
        elif code == "D":
            changes.append(FileChange(ChangeStatus.DELETED, path))
        else:
            # M, T (type change) and anything else git may report for a path that still exists.
            changes.append(FileChange(ChangeStatus.MODIFIED, path))
    return changes


def _decode_paths(output: bytes) -> str:
    # Git paths are bytes; a path that is not UTF-8 gets U+FFFD for its bad bytes instead of failing the poll
    # (the journal stores text, so the original bytes cannot be kept).
    return output.decode(errors="replace")


def _require_url(url: str) -> None:
    if not url or url.startswith("-"):
        raise GitError("The repository URL is not valid")
    try:
        password = urlsplit(url).password
    except ValueError:
        raise GitError("The repository URL is not valid") from None
    if password:
        raise GitError("The repository URL must not carry a password; store it as the repository credential")


def _is_mirror(mirror: Path) -> bool:
    # An interrupted `git init` can leave the directory without HEAD; init runs again (it is idempotent).
    return (mirror / "HEAD").is_file()


def _require_commit(commit: str) -> None:
    if not COMMIT_PATTERN.fullmatch(commit):
        raise GitError(f"{commit!r} is not a full commit id")


def _tail(stderr: bytes, secret: Secret | None = None) -> str:
    text = stderr.decode(errors="replace").strip()
    if secret is not None:
        text = text.replace(secret.reveal(), MASK)
    return text[-ERROR_LIMIT:] or "no output"
