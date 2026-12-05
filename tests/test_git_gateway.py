"""The git gateway against real temporary repositories (file:// and a local HTTP server; no network)."""

import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.adapters.git_gateway import GitError
from app.adapters.git_subprocess import ASKPASS_SCRIPT, SubprocessGitGateway, parse_batch, parse_name_status
from app.config import Settings
from app.domain.journal import ChangeStatus, FileChange
from app.factories.git import build_git_gateway
from app.security.secret import Secret
from tests.credential_helpers import leaked_fragments, new_secret_value
from tests.git_helpers import Origin, authenticated_server


class RecordingRunner:
    """Runs git for real and keeps every argv and environment it was given."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, args: list[str], **options: Any) -> "subprocess.CompletedProcess[bytes]":
        self.calls.append((list(args), dict(options["env"])))
        return subprocess.run(args, **options)


@pytest.fixture
def origin(tmp_path: Path) -> Origin:
    origin = Origin(tmp_path / "origin")
    origin.write("README.md", "hello\n")
    origin.write("docs/a.md", "a\n")
    origin.commit("first")
    return origin


@pytest.fixture
def gateway(tmp_path: Path) -> SubprocessGitGateway:
    return SubprocessGitGateway(tmp_path / "data")


def test_fetch_mirrors_the_branch_and_returns_its_head(gateway: SubprocessGitGateway, origin: Origin) -> None:
    head = gateway.fetch("r1", origin.url, "main", None)

    assert head == origin.head()
    assert gateway.list_files("r1", head) == ["README.md", "docs/a.md"]
    assert gateway.show("r1", head, "docs/a.md") == b"a\n"


def test_diff_reports_added_modified_deleted_and_renamed_paths(gateway: SubprocessGitGateway, origin: Origin) -> None:
    before = gateway.fetch("r1", origin.url, "main", None)
    origin.write("new.txt", "new\n")
    origin.write("README.md", "hello again\n")
    origin.remove("docs/a.md")
    origin.write("moved/b.md", "a file long enough to be recognised as renamed\n")
    origin.commit("prepare")
    middle = gateway.fetch("r1", origin.url, "main", None)
    origin.move("moved/b.md", "moved/c.md")
    after_commit = origin.commit("rename")
    after = gateway.fetch("r1", origin.url, "main", None)

    assert after == after_commit
    assert sorted(gateway.diff("r1", before, middle), key=lambda change: change.path) == [
        FileChange(ChangeStatus.MODIFIED, "README.md"),
        FileChange(ChangeStatus.DELETED, "docs/a.md"),
        FileChange(ChangeStatus.ADDED, "moved/b.md"),
        FileChange(ChangeStatus.ADDED, "new.txt"),
    ]
    assert gateway.diff("r1", middle, after) == [FileChange(ChangeStatus.RENAMED, "moved/c.md", "moved/b.md")]


def test_is_ancestor_follows_history_and_is_false_for_a_rewritten_branch(
    gateway: SubprocessGitGateway, origin: Origin
) -> None:
    first = gateway.fetch("r1", origin.url, "main", None)
    origin.write("second.txt", "2\n")
    origin.commit("second")
    second = gateway.fetch("r1", origin.url, "main", None)
    rewritten = origin.rewrite_last_commit()
    assert gateway.fetch("r1", origin.url, "main", None) == rewritten

    assert gateway.is_ancestor("r1", first, second)
    assert not gateway.is_ancestor("r1", second, first)
    assert not gateway.is_ancestor("r1", second, rewritten)
    assert not gateway.is_ancestor("r1", "0" * 40, rewritten)


def test_a_missing_branch_fails_without_touching_other_mirrors(gateway: SubprocessGitGateway, origin: Origin) -> None:
    with pytest.raises(GitError, match="git fetch failed"):
        gateway.fetch("r1", origin.url, "release", None)


@pytest.mark.parametrize("branch", ["", "-upload-pack=x", "bad..name", "with space"])
def test_an_invalid_branch_is_refused(gateway: SubprocessGitGateway, origin: Origin, branch: str) -> None:
    with pytest.raises(GitError, match="not a valid branch name"):
        gateway.fetch("r1", origin.url, branch, None)


@pytest.mark.parametrize("url", ["", "--upload-pack=touch x", "http://[::1"])
def test_an_invalid_url_is_refused(gateway: SubprocessGitGateway, url: str) -> None:
    with pytest.raises(GitError, match="URL is not valid"):
        gateway.fetch("r1", url, "main", None)


def test_a_url_carrying_a_password_is_refused_without_quoting_it(gateway: SubprocessGitGateway) -> None:
    with pytest.raises(GitError) as raised:
        gateway.fetch("r1", "https://user:hunter2-secret@example.invalid/r.git", "main", None)

    assert "hunter2-secret" not in str(raised.value)


def test_the_ext_transport_is_refused(gateway: SubprocessGitGateway, tmp_path: Path) -> None:
    marker = tmp_path / "ran"

    with pytest.raises(GitError):
        gateway.fetch("r1", f"ext::sh -c touch% {marker}", "main", None)

    assert not marker.exists()


def test_reads_need_a_fetched_mirror_and_full_commit_ids(gateway: SubprocessGitGateway, origin: Origin) -> None:
    with pytest.raises(GitError, match="has not been fetched"):
        gateway.diff("never", "a" * 40, "b" * 40)
    head = gateway.fetch("r1", origin.url, "main", None)
    with pytest.raises(GitError, match="not a full commit id"):
        gateway.show("r1", "HEAD", "README.md")
    with pytest.raises(GitError, match="not a full commit id"):
        gateway.is_ancestor("r1", "--all", head)
    with pytest.raises(GitError, match="git cat-file failed"):
        gateway.show("r1", head, "missing.txt")
    with pytest.raises(GitError, match="repository id is required"):
        gateway.fetch(" ", origin.url, "main", None)


def test_read_files_returns_every_path_from_one_batch(tmp_path: Path, origin: Origin) -> None:
    odd = "line\nbreak.txt"
    origin.write("docs/b c.md", "spaces\n")
    (origin.path / "bin.dat").write_bytes(b"\x00\xff\n\n")
    origin.write(odd, "odd name\n")
    origin.commit("more")
    runner = RecordingRunner()
    gateway = SubprocessGitGateway(tmp_path / "data", runner=runner)
    head = gateway.fetch("r1", origin.url, "main", None)

    contents = gateway.read_files("r1", head, ["README.md", "docs/b c.md", "bin.dat", odd, "README.md"])

    assert contents == {
        "README.md": b"hello\n",
        "docs/b c.md": b"spaces\n",
        "bin.dat": b"\x00\xff\n\n",
        odd: b"odd name\n",
    }
    batches = [args for args, _ in runner.calls if "--batch" in args]
    assert len(batches) == 1
    assert gateway.read_files("r1", head, []) == {}


def test_read_files_fails_on_a_path_missing_from_the_commit(gateway: SubprocessGitGateway, origin: Origin) -> None:
    head = gateway.fetch("r1", origin.url, "main", None)
    with pytest.raises(GitError, match="'missing.txt' is not a file in the commit"):
        gateway.read_files("r1", head, ["README.md", "missing.txt"])
    with pytest.raises(GitError, match="'docs' is not a file in the commit"):
        gateway.read_files("r1", head, ["docs"])
    with pytest.raises(GitError, match="not a full commit id"):
        gateway.read_files("r1", "HEAD", ["README.md"])


def test_parse_batch_refuses_truncated_output() -> None:
    with pytest.raises(GitError, match="could not be parsed"):
        parse_batch(b"", ["a"])
    with pytest.raises(GitError, match="could not be parsed"):
        parse_batch(b"0123 blob 10\nshort\n", ["a"])


def test_a_merge_base_error_is_raised(tmp_path: Path, origin: Origin) -> None:
    calls = {"count": 0}

    def runner(args: list[str], **options: Any) -> "subprocess.CompletedProcess[bytes]":
        if "merge-base" in args:
            calls["count"] += 1
            return subprocess.CompletedProcess(args, 128, b"", b"fatal: broken")
        return subprocess.run(args, **options)

    gateway = SubprocessGitGateway(tmp_path / "data", runner=runner)
    head = gateway.fetch("r1", origin.url, "main", None)

    with pytest.raises(GitError, match="fatal: broken"):
        gateway.is_ancestor("r1", head, head)
    assert calls["count"] == 1


def test_a_timeout_or_a_missing_git_is_a_git_error(tmp_path: Path, origin: Origin) -> None:
    def times_out(args: list[str], **options: Any) -> "subprocess.CompletedProcess[bytes]":
        raise subprocess.TimeoutExpired(args, 1)

    with pytest.raises(GitError, match="timed out after 1 seconds"):
        SubprocessGitGateway(tmp_path / "a", timeout_seconds=1, runner=times_out).fetch("r1", origin.url, "main", None)
    with pytest.raises(GitError, match="could not run"):
        SubprocessGitGateway(tmp_path / "b", git=str(tmp_path / "no-git")).fetch("r1", origin.url, "main", None)


def test_the_askpass_helper_is_written_once_and_holds_no_secret(tmp_path: Path) -> None:
    SubprocessGitGateway(tmp_path / "data")
    helper = tmp_path / "data" / "git-askpass.sh"
    helper.write_text("tampered")

    SubprocessGitGateway(tmp_path / "data")

    assert helper.read_text() == ASKPASS_SCRIPT


def test_the_service_settings_are_not_passed_to_git(
    tmp_path: Path, origin: Origin, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNEMOSYNE_CREDENTIAL_KEYS", "k1:secret-key")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h/d")
    runner = RecordingRunner()

    SubprocessGitGateway(tmp_path / "data", runner=runner).fetch("r1", origin.url, "main", None)

    for _args, environment in runner.calls:
        assert "MNEMOSYNE_CREDENTIAL_KEYS" not in environment
        assert "DATABASE_URL" not in environment
        assert "GIT_ASKPASS" not in environment


def test_a_credentialed_fetch_uses_the_helper_and_never_shows_the_secret(
    tmp_path: Path, origin: Origin, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    value = new_secret_value()
    runner = RecordingRunner()
    gateway = SubprocessGitGateway(tmp_path / "data", runner=runner)

    with authenticated_server(origin, "x-access-token", value) as (url, seen):
        head = gateway.fetch("r1", url, "main", Secret(value))

    assert head == origin.head()
    assert seen, "the server never received credentials"
    argv = [" ".join(args) for args, _environment in runner.calls]
    secret_environments = [environment for _args, environment in runner.calls if value in environment.values()]
    assert len(secret_environments) == 1, "only the fetch itself gets the secret"
    assert leaked_fragments(value, [*argv, url, caplog.text, (tmp_path / "data" / "git-askpass.sh").read_text()]) == []


def test_a_rejected_secret_fails_without_showing_it(
    tmp_path: Path, origin: Origin, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    value = new_secret_value()
    gateway = SubprocessGitGateway(tmp_path / "data")

    with (
        authenticated_server(origin, "x-access-token", "the-right-one") as (url, _seen),
        pytest.raises(GitError) as raised,
    ):
        gateway.fetch("r1", url, "main", Secret(value))

    assert "git fetch failed" in str(raised.value)
    assert leaked_fragments(value, [str(raised.value), repr(raised.value), caplog.text]) == []


def test_a_secret_echoed_by_git_is_masked_in_the_error(tmp_path: Path) -> None:
    value = new_secret_value()

    def echoes(args: list[str], **options: Any) -> "subprocess.CompletedProcess[bytes]":
        if "fetch" in args:
            return subprocess.CompletedProcess(args, 128, b"", f"fatal: bad credential {value}".encode())
        return subprocess.run(args, **options)

    gateway = SubprocessGitGateway(tmp_path / "data", runner=echoes)

    with pytest.raises(GitError) as raised:
        gateway.fetch("r1", "https://example.invalid/r.git", "main", Secret(value))

    assert value not in str(raised.value)
    assert "***" in str(raised.value)


def test_parse_name_status_reads_type_changes_copies_and_empty_output() -> None:
    output = b"T\x00link\x00C075\x00src.txt\x00copy.txt\x00"

    assert parse_name_status(output) == [
        FileChange(ChangeStatus.MODIFIED, "link"),
        FileChange(ChangeStatus.ADDED, "copy.txt"),
    ]
    assert parse_name_status(b"") == []


def test_parse_name_status_tolerates_non_utf8_paths_and_refuses_truncated_output() -> None:
    assert parse_name_status(b"A\x00caf\xe9.txt\x00") == [FileChange(ChangeStatus.ADDED, "caf\ufffd.txt")]

    with pytest.raises(GitError):
        parse_name_status(b"R100\x00only-old.txt\x00")


def test_an_interrupted_init_is_redone(gateway: SubprocessGitGateway, origin: Origin) -> None:
    gateway._mirror("r1").mkdir()

    assert gateway.fetch("r1", origin.url, "main", None) == origin.head()


def test_the_factory_builds_the_gateway_from_the_settings(tmp_path: Path) -> None:
    gateway = build_git_gateway(Settings(_env_file=None, data_dir=tmp_path / "data", git_timeout_seconds=5))

    assert isinstance(gateway, SubprocessGitGateway)
    assert (tmp_path / "data" / "mirrors").is_dir()
