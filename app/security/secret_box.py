"""AES-256-GCM sealing of repository credentials, bound to their repository id, with key rotation."""

import base64
import binascii
import os
from collections.abc import Mapping
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.security.secret import Secret

KEY_BYTES = 32
NONCE_BYTES = 12


class CredentialKeyError(Exception):
    """The key configuration is missing or invalid, or a sealed value names a key that is not configured.

    Messages name key ids and setting names only, never key material or secrets.
    """


class CredentialDecryptionError(Exception):
    """A sealed value does not open: wrong key, another repository's ciphertext, or tampered data."""


@dataclass(frozen=True)
class SealedSecret:
    """What is stored: the key id it was sealed with, the nonce and the ciphertext (with the GCM tag)."""

    key_id: str
    nonce: bytes
    ciphertext: bytes

    def __repr__(self) -> str:
        return f"SealedSecret(key_id={self.key_id!r})"


def parse_keys(spec: str) -> dict[str, bytes]:
    """Parses `id1:base64key,id2:base64key` (MNEMOSYNE_CREDENTIAL_KEYS); each key must be 32 bytes."""
    keys: dict[str, bytes] = {}
    for entry in (part.strip() for part in spec.split(",")):
        if not entry:
            continue
        key_id, separator, encoded = entry.partition(":")
        key_id = key_id.strip()
        if not separator or not key_id:
            raise CredentialKeyError("MNEMOSYNE_CREDENTIAL_KEYS entries must look like <key id>:<base64 key>")
        if key_id in keys:
            raise CredentialKeyError(f"MNEMOSYNE_CREDENTIAL_KEYS lists key id {key_id!r} twice")
        try:
            key = base64.b64decode(encoded.strip(), validate=True)
        except (binascii.Error, ValueError):
            raise CredentialKeyError(f"Credential key {key_id!r} is not valid base64") from None
        if len(key) != KEY_BYTES:
            raise CredentialKeyError(f"Credential key {key_id!r} must be {KEY_BYTES} bytes (AES-256)")
        keys[key_id] = key
    if not keys:
        raise CredentialKeyError("MNEMOSYNE_CREDENTIAL_KEYS lists no keys")
    return keys


class SecretBox:
    """Seals and opens secrets with AES-256-GCM; the repository id is the associated data."""

    def __init__(self, keys: Mapping[str, bytes], current_key_id: str) -> None:
        if current_key_id not in keys:
            raise CredentialKeyError(f"The current credential key id {current_key_id!r} is not configured")
        for key_id, key in keys.items():
            if len(key) != KEY_BYTES:
                raise CredentialKeyError(f"Credential key {key_id!r} must be {KEY_BYTES} bytes (AES-256)")
        self._ciphers = {key_id: AESGCM(key) for key_id, key in keys.items()}
        self._current_key_id = current_key_id

    @property
    def current_key_id(self) -> str:
        return self._current_key_id

    def seal(self, repository_id: str, secret: Secret) -> SealedSecret:
        """Encrypts `secret` with the current key, bound to `repository_id`."""
        nonce = os.urandom(NONCE_BYTES)
        cipher = self._ciphers[self._current_key_id]
        ciphertext = cipher.encrypt(nonce, secret.reveal().encode("utf-8"), _associated_data(repository_id))
        return SealedSecret(self._current_key_id, nonce, ciphertext)

    def open(self, repository_id: str, sealed: SealedSecret) -> Secret:
        """Decrypts `sealed`; fails if it was sealed for another repository, with another key, or was altered."""
        cipher = self._ciphers.get(sealed.key_id)
        if cipher is None:
            raise CredentialKeyError(
                f"The credential for repository {repository_id!r} was sealed with key id {sealed.key_id!r}, "
                "which is not configured"
            )
        try:
            plaintext = cipher.decrypt(sealed.nonce, sealed.ciphertext, _associated_data(repository_id))
        except InvalidTag:
            raise CredentialDecryptionError(
                f"The credential for repository {repository_id!r} does not decrypt with key id {sealed.key_id!r}"
            ) from None
        return Secret(plaintext.decode("utf-8"))


def _associated_data(repository_id: str) -> bytes:
    return repository_id.encode("utf-8")
