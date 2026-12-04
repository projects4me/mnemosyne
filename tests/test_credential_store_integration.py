"""The credential store against Postgres: nothing readable at rest, binding, rotation, and no secret in logs/errors."""

import logging
from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, text

from app.repositories.credential_store import CredentialStore
from app.security.redaction import SecretRedactor
from app.security.secret import Secret
from app.security.secret_box import CredentialDecryptionError, CredentialKeyError, SecretBox
from tests.credential_helpers import box_with, leaked_fragments, new_key, new_secret_value


@pytest.fixture
def value() -> str:
    return new_secret_value()


@pytest.fixture
def key() -> bytes:
    return new_key()


@pytest.fixture
def box(key: bytes) -> SecretBox:
    return box_with("k1", k1=key)


@pytest.fixture
def store(db_connection: Connection, box: SecretBox) -> CredentialStore:
    return CredentialStore(db_connection, box, SecretRedactor())


@pytest.fixture
def all_logs(caplog: pytest.LogCaptureFixture) -> Iterator[pytest.LogCaptureFixture]:
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger="sqlalchemy")
    yield caplog


def raw_table(connection: Connection) -> list[str | bytes]:
    """Every stored value, as Postgres renders the rows and as the raw column bytes."""
    rendered = connection.execute(text("SELECT t::text FROM repository_credentials t")).scalars().all()
    rows = connection.execute(text("SELECT * FROM repository_credentials")).all()
    values: list[str | bytes] = list(rendered)
    for row in rows:
        values.extend(item if isinstance(item, bytes) else str(item) for item in row)
    return values


def log_text(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [caplog.text] + [record.getMessage() + (record.exc_text or "") for record in caplog.records]


def test_set_then_get_returns_the_secret(store: CredentialStore, value: str) -> None:
    store.set("repo-1", Secret(value))

    secret = store.get("repo-1")

    assert secret is not None
    assert secret.reveal() == value


def test_get_of_an_unknown_repository_is_none(store: CredentialStore) -> None:
    assert store.get("unknown") is None


def test_set_replaces_the_earlier_secret(store: CredentialStore, db_connection: Connection) -> None:
    store.set("repo-1", Secret("first-secret"))
    store.set("repo-1", Secret("second-secret"))

    assert store.get("repo-1") == Secret("second-secret")
    assert db_connection.execute(text("SELECT count(*) FROM repository_credentials")).scalar_one() == 1


@pytest.mark.parametrize("repository_id", ["", "  ", "repo-1 ", " repo-1"])
def test_every_operation_refuses_a_blank_or_padded_repository_id(store: CredentialStore, repository_id: str) -> None:
    with pytest.raises(ValueError, match="repository id"):
        store.set(repository_id, Secret("value"))
    with pytest.raises(ValueError, match="repository id"):
        store.get(repository_id)
    with pytest.raises(ValueError, match="repository id"):
        store.delete(repository_id)


def test_delete_removes_the_secret(store: CredentialStore) -> None:
    store.set("repo-1", Secret("value"))

    assert store.delete("repo-1") is True
    assert store.get("repo-1") is None
    assert store.delete("repo-1") is False


def test_the_raw_table_holds_no_part_of_the_secret(
    store: CredentialStore, db_connection: Connection, value: str
) -> None:
    store.set("repo-1", Secret(value))

    stored = raw_table(db_connection)

    assert stored
    assert leaked_fragments(value, stored) == []


def test_a_ciphertext_moved_to_another_repository_fails_to_decrypt(
    store: CredentialStore, db_connection: Connection, value: str, all_logs: pytest.LogCaptureFixture
) -> None:
    store.set("repo-1", Secret(value))
    db_connection.execute(text("UPDATE repository_credentials SET repository_id = 'repo-2'"))

    with pytest.raises(CredentialDecryptionError, match="repo-2") as raised:
        store.get("repo-2")

    assert leaked_fragments(value, [str(raised.value), repr(raised.value), *log_text(all_logs)]) == []


def test_a_wrong_key_fails_with_a_clear_error_and_no_secret(
    store: CredentialStore, db_connection: Connection, value: str, all_logs: pytest.LogCaptureFixture
) -> None:
    store.set("repo-1", Secret(value))
    wrong = CredentialStore(db_connection, box_with("k1", k1=new_key()), SecretRedactor())

    with pytest.raises(CredentialDecryptionError, match="does not decrypt with key id 'k1'") as raised:
        wrong.get("repo-1")

    assert leaked_fragments(value, [str(raised.value), repr(raised.value), *log_text(all_logs)]) == []


def test_a_missing_key_fails_with_a_clear_error_and_no_secret(
    store: CredentialStore, db_connection: Connection, value: str, all_logs: pytest.LogCaptureFixture
) -> None:
    store.set("repo-1", Secret(value))
    missing = CredentialStore(db_connection, box_with("k2", k2=new_key()), SecretRedactor())

    with pytest.raises(CredentialKeyError, match="'k1', which is not configured") as raised:
        missing.get("repo-1")

    assert leaked_fragments(value, [str(raised.value), repr(raised.value), *log_text(all_logs)]) == []


def test_rotation_keeps_old_secrets_readable_and_re_encrypts_them(
    store: CredentialStore, db_connection: Connection, key: bytes, value: str, all_logs: pytest.LogCaptureFixture
) -> None:
    store.set("repo-1", Secret(value))
    store.set("repo-2", Secret("other-secret"))
    k2 = new_key()
    rotated = CredentialStore(db_connection, box_with("k2", k1=key, k2=k2), SecretRedactor())

    # Before rotating, the new configuration still reads what the old key sealed.
    assert rotated.get("repo-1") == Secret(value)
    assert rotated.rotate() == 2
    assert rotated.rotate() == 0

    rows = db_connection.execute(text("SELECT key_id, rotated_at FROM repository_credentials")).all()
    assert {row.key_id for row in rows} == {"k2"}
    assert all(row.rotated_at is not None for row in rows)
    only_new = CredentialStore(db_connection, box_with("k2", k2=k2), SecretRedactor())
    assert only_new.get("repo-1") == Secret(value)
    assert only_new.get("repo-2") == Secret("other-secret")
    assert leaked_fragments(value, [*raw_table(db_connection), *log_text(all_logs)]) == []


def test_set_and_get_log_nothing_of_the_secret(
    store: CredentialStore, value: str, all_logs: pytest.LogCaptureFixture
) -> None:
    store.set("repo-1", Secret(value))
    store.get("repo-1")
    store.delete("repo-1")

    assert any("repo-1" in record.getMessage() for record in all_logs.records)
    assert leaked_fragments(value, log_text(all_logs)) == []


def test_the_store_tells_the_redactor_about_the_secrets_it_handles(db_connection: Connection, box: SecretBox) -> None:
    redactor = SecretRedactor()
    store = CredentialStore(db_connection, box, redactor)
    store.set("repo-1", Secret("first-secret"))

    assert redactor.redact("first-secret") == "***"
    assert CredentialStore(db_connection, box, (reader := SecretRedactor())).get("repo-1") is not None
    assert reader.redact("first-secret") == "***"


def test_rotation_tells_the_redactor_about_the_secrets_it_re_encrypts(
    store: CredentialStore, db_connection: Connection, key: bytes
) -> None:
    store.set("repo-1", Secret("rotated-secret"))
    redactor = SecretRedactor()

    assert CredentialStore(db_connection, box_with("k2", k1=key, k2=new_key()), redactor).rotate() == 1
    assert redactor.redact("rotated-secret") == "***"
