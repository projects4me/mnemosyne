"""`python -m app.cli credentials …`: the secret comes from stdin only and never shows in output or errors."""

import io
import uuid
from collections.abc import Iterator

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, text

from app.cli import EXIT_ERROR, EXIT_NOT_FOUND, EXIT_OK, main
from app.config import Settings
from app.repositories.credential_store import CredentialStore
from app.security.redaction import SecretRedactor
from tests.credential_helpers import box_with, keys_spec, leaked_fragments, new_key, new_secret_value


def settings_for(database_url: str | None, keys: str | None = None, current: str | None = None) -> Settings:
    # model_copy, because the DATABASE_URL in the test environment wins over a database_url keyword.
    return Settings(_env_file=None).model_copy(
        update={
            "database_url": database_url,
            "credential_keys": SecretStr(keys) if keys is not None else None,
            "credential_key_id": current,
        }
    )


@pytest.fixture
def database_url(migrated_engine: Engine) -> str:
    return migrated_engine.url.render_as_string(hide_password=False)


@pytest.fixture
def repository_id(migrated_engine: Engine) -> Iterator[str]:
    """A repository id of this test's own; its row is removed afterwards (the CLI commits)."""
    repository_id = f"cli-{uuid.uuid4().hex}"
    yield repository_id
    with migrated_engine.begin() as connection:
        connection.execute(text("DELETE FROM repository_credentials WHERE repository_id = :id"), {"id": repository_id})


def test_set_reads_stdin_and_delete_removes(
    migrated_engine: Engine, database_url: str, repository_id: str, capsys: pytest.CaptureFixture[str]
) -> None:
    key, value = new_key(), new_secret_value()
    settings = settings_for(database_url, keys_spec(k1=key), "k1")

    assert main(["credentials", "set", repository_id], io.StringIO(value + "\n"), settings) == EXIT_OK
    with migrated_engine.connect() as connection:
        stored = CredentialStore(connection, box_with("k1", k1=key), SecretRedactor()).get(repository_id)
    assert stored is not None
    assert stored.reveal() == value

    assert main(["credentials", "delete", repository_id], None, settings) == EXIT_OK
    assert main(["credentials", "delete", repository_id], None, settings) == EXIT_NOT_FOUND
    output = capsys.readouterr()
    assert "Stored the credential" in output.out
    assert "No credential stored" in output.err
    assert leaked_fragments(value, [output.out, output.err]) == []


def test_rotate_re_encrypts_with_the_current_key(
    migrated_engine: Engine, database_url: str, repository_id: str, capsys: pytest.CaptureFixture[str]
) -> None:
    old, new = new_key(), new_key()
    value = new_secret_value()
    main(["credentials", "set", repository_id], io.StringIO(value), settings_for(database_url, keys_spec(k1=old), "k1"))

    code = main(["credentials", "rotate"], None, settings_for(database_url, keys_spec(k1=old, k2=new), "k2"))

    assert code == EXIT_OK
    assert "Re-encrypted 1 credential(s) with key id k2" in capsys.readouterr().out
    with migrated_engine.connect() as connection:
        stored = CredentialStore(connection, box_with("k2", k2=new), SecretRedactor()).get(repository_id)
    assert stored is not None
    assert stored.reveal() == value


def test_a_wrong_key_is_reported_without_the_secret(
    database_url: str, repository_id: str, capsys: pytest.CaptureFixture[str]
) -> None:
    value = new_secret_value()
    sealing = settings_for(database_url, keys_spec(k1=new_key()), "k1")
    main(["credentials", "set", repository_id], io.StringIO(value), sealing)

    wrong = settings_for(database_url, keys_spec(k1=new_key(), k2=new_key()), "k2")
    code = main(["credentials", "rotate"], None, wrong)

    output = capsys.readouterr()
    assert code == EXIT_ERROR
    assert "does not decrypt with key id 'k1'" in output.err
    assert leaked_fragments(value, [output.out, output.err]) == []


def test_missing_keys_are_a_clear_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["credentials", "delete", "repo"], None, settings_for("postgresql+psycopg://x/y")) == EXIT_ERROR
    assert "MNEMOSYNE_CREDENTIAL_KEYS is not set" in capsys.readouterr().err


def test_a_missing_current_key_id_is_a_clear_error(capsys: pytest.CaptureFixture[str]) -> None:
    settings = settings_for("postgresql+psycopg://x/y", keys_spec(k1=new_key()))

    assert main(["credentials", "delete", "repo"], None, settings) == EXIT_ERROR
    assert "MNEMOSYNE_CREDENTIAL_KEY_ID is not set" in capsys.readouterr().err


def test_set_needs_a_secret_on_stdin(capsys: pytest.CaptureFixture[str]) -> None:
    settings = settings_for("postgresql+psycopg://x/y", keys_spec(k1=new_key()), "k1")

    assert main(["credentials", "set", "repo"], io.StringIO("\n"), settings) == EXIT_ERROR
    assert "No secret on stdin" in capsys.readouterr().err


@pytest.mark.parametrize("action", ["set", "delete"])
@pytest.mark.parametrize("repository_id", ["", "   ", "repo ", " repo"])
def test_a_blank_or_padded_repository_id_is_refused(
    action: str, repository_id: str, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = settings_for("postgresql+psycopg://x/y", keys_spec(k1=new_key()), "k1")

    assert main(["credentials", action, repository_id], io.StringIO("value"), settings) == EXIT_ERROR
    assert "error: " in (error := capsys.readouterr().err)
    assert "repository id" in error


def test_a_secret_that_is_not_utf8_is_a_clear_error(capsys: pytest.CaptureFixture[str]) -> None:
    settings = settings_for("postgresql+psycopg://x/y", keys_spec(k1=new_key()), "k1")
    stdin = io.TextIOWrapper(io.BytesIO(b"\xff\xfesecret"), encoding="utf-8")

    assert main(["credentials", "set", "repo"], stdin, settings) == EXIT_ERROR
    assert "not valid UTF-8" in capsys.readouterr().err


def test_a_missing_database_url_is_a_clear_error(capsys: pytest.CaptureFixture[str]) -> None:
    settings = settings_for(None, keys_spec(k1=new_key()), "k1")

    assert main(["credentials", "rotate"], None, settings) == EXIT_ERROR
    assert "Set DATABASE_URL" in capsys.readouterr().err


def test_a_database_error_names_only_its_class(capsys: pytest.CaptureFixture[str]) -> None:
    value = new_secret_value()
    url = "postgresql+psycopg://user:db-password-123@127.0.0.1:1/none"
    settings = settings_for(url, keys_spec(k1=new_key()), "k1")

    assert main(["credentials", "set", "repo"], io.StringIO(value), settings) == EXIT_ERROR

    error = capsys.readouterr().err
    assert "error: database error (OperationalError)" in error
    assert "db-password-123" not in error
    assert leaked_fragments(value, [error]) == []


def test_the_secret_is_never_an_argument() -> None:
    with pytest.raises(SystemExit):
        main(["credentials", "set", "repo", "the-secret"], io.StringIO(""), settings_for(None))
