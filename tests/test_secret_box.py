import base64
from dataclasses import replace

import pytest

from app.security.secret import Secret
from app.security.secret_box import (
    CredentialDecryptionError,
    CredentialKeyError,
    SealedSecret,
    SecretBox,
    parse_keys,
)
from tests.credential_helpers import box_with, keys_spec, leaked_fragments, new_key, new_secret_value


def test_seal_and_open_round_trip() -> None:
    box = box_with("k1", k1=new_key())
    value = new_secret_value()

    sealed = box.seal("repo-1", Secret(value))

    assert sealed.key_id == "k1"
    assert len(sealed.nonce) == 12
    assert leaked_fragments(value, [sealed.nonce, sealed.ciphertext, repr(sealed)]) == []
    assert box.open("repo-1", sealed).reveal() == value


def test_each_seal_uses_a_fresh_nonce() -> None:
    box = box_with("k1", k1=new_key())

    first, second = box.seal("repo-1", Secret("same")), box.seal("repo-1", Secret("same"))

    assert first.nonce != second.nonce
    assert first.ciphertext != second.ciphertext


def test_a_ciphertext_moved_to_another_repository_fails_to_decrypt() -> None:
    box = box_with("k1", k1=new_key())
    value = new_secret_value()
    sealed = box.seal("repo-1", Secret(value))

    with pytest.raises(CredentialDecryptionError, match="repo-2") as raised:
        box.open("repo-2", sealed)

    assert leaked_fragments(value, [str(raised.value), repr(raised.value)]) == []
    assert raised.value.__cause__ is None


def test_a_wrong_key_fails_with_a_clear_error() -> None:
    value = new_secret_value()
    sealed = box_with("k1", k1=new_key()).seal("repo-1", Secret(value))

    with pytest.raises(CredentialDecryptionError, match="does not decrypt with key id 'k1'") as raised:
        box_with("k1", k1=new_key()).open("repo-1", sealed)

    assert leaked_fragments(value, [str(raised.value)]) == []


def test_a_missing_key_fails_with_a_clear_error() -> None:
    sealed = box_with("old", old=new_key()).seal("repo-1", Secret("value"))

    with pytest.raises(CredentialKeyError, match="key id 'old', which is not configured"):
        box_with("new", new=new_key()).open("repo-1", sealed)


def test_tampered_ciphertext_fails() -> None:
    box = box_with("k1", k1=new_key())
    sealed = box.seal("repo-1", Secret("value"))
    tampered = replace(sealed, ciphertext=bytes([sealed.ciphertext[0] ^ 1]) + sealed.ciphertext[1:])

    with pytest.raises(CredentialDecryptionError):
        box.open("repo-1", tampered)


def test_a_box_with_a_new_current_key_opens_old_secrets_and_seals_with_the_new_key() -> None:
    old_key, new_key_bytes = new_key(), new_key()
    sealed = box_with("old", old=old_key).seal("repo-1", Secret("value"))
    rotated_box = box_with("new", old=old_key, new=new_key_bytes)

    resealed = rotated_box.seal("repo-1", rotated_box.open("repo-1", sealed))

    assert resealed.key_id == "new"
    assert box_with("new", new=new_key_bytes).open("repo-1", resealed).reveal() == "value"
    # The old ciphertext stays readable while the old key is configured.
    assert rotated_box.open("repo-1", sealed).reveal() == "value"


def test_the_current_key_must_be_configured() -> None:
    with pytest.raises(CredentialKeyError, match="'missing' is not configured"):
        SecretBox({"k1": new_key()}, "missing")


def test_keys_must_be_32_bytes() -> None:
    with pytest.raises(CredentialKeyError, match="'short' must be 32 bytes"):
        SecretBox({"short": b"x" * 16}, "short")


def test_parse_keys_reads_several_keys() -> None:
    first, second = new_key(), new_key()

    assert parse_keys(f" {keys_spec(a=first)} , {keys_spec(b=second)} ,") == {"a": first, "b": second}


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("", "lists no keys"),
        ("nokey", "must look like"),
        (":abc", "must look like"),
        ("k1:not base64!", "'k1' is not valid base64"),
        (f"k1:{base64.b64encode(b'short').decode()}", "'k1' must be 32 bytes"),
    ],
)
def test_parse_keys_rejects_bad_specs(spec: str, message: str) -> None:
    with pytest.raises(CredentialKeyError, match=message) as raised:
        parse_keys(spec)

    assert raised.value.__cause__ is None


def test_parse_keys_rejects_a_duplicate_key_id() -> None:
    key = new_key()
    with pytest.raises(CredentialKeyError, match="'k1' twice"):
        parse_keys(f"{keys_spec(k1=key)},{keys_spec(k1=key)}")


def test_key_errors_never_contain_key_material() -> None:
    encoded = base64.b64encode(b"z" * 31).decode()

    with pytest.raises(CredentialKeyError) as raised:
        parse_keys(f"k1:{encoded}")

    assert encoded not in str(raised.value)


def test_sealed_secret_repr_shows_only_the_key_id() -> None:
    assert repr(SealedSecret("k1", b"nonce", b"ciphertext")) == "SealedSecret(key_id='k1')"
