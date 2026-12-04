"""Builds the credential SecretBox from the settings."""

from app.config import Settings
from app.security.secret_box import CredentialKeyError, SecretBox, parse_keys


def build_secret_box(settings: Settings) -> SecretBox:
    """The SecretBox for MNEMOSYNE_CREDENTIAL_KEYS and MNEMOSYNE_CREDENTIAL_KEY_ID; a clear error if either is unset."""
    if settings.credential_keys is None or not settings.credential_keys.get_secret_value().strip():
        raise CredentialKeyError("MNEMOSYNE_CREDENTIAL_KEYS is not set")
    if not settings.credential_key_id:
        raise CredentialKeyError("MNEMOSYNE_CREDENTIAL_KEY_ID is not set")
    return SecretBox(parse_keys(settings.credential_keys.get_secret_value()), settings.credential_key_id)
