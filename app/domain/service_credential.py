"""Mnemosyne's own Gaia service credential (kind mnemosyne): who the service signs in to Gaia as."""

from dataclasses import dataclass

from app.security.secret import Secret


@dataclass(frozen=True)
class ServiceCredential:
    """The OAuth client id and secret, and the Gaia serviceclient record id when Gaia gave one.

    The secret is a Secret, so repr() and logs show `***`.
    """

    client_id: str
    client_secret: Secret
    service_client_id: str | None = None
