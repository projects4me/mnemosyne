"""Builds Mnemosyne's Gaia service identity from the settings: fixed credential, stored, or enrolled (D-009)."""

import httpx

from app.adapters.gaia_client import GaiaClient
from app.adapters.gaia_enrollment import GaiaEnrollmentClient
from app.config import Settings
from app.domain.service_credential import ServiceCredential
from app.factories.credentials import build_secret_box
from app.repositories.service_credential_file import FILE_NAME, FileServiceCredentialStore
from app.security.secret import Secret
from app.services.enrollment import Enroller
from app.services.service_identity import ServiceIdentity


def fixed_credential_set(settings: Settings) -> bool:
    """True when MNEMOSYNE_GAIA_CLIENT_ID or _SECRET is set: then they are used and the service never enrolls."""
    return bool(settings.gaia_client_id.strip() or settings.gaia_client_secret.get_secret_value().strip())


def credential_keys_set(settings: Settings) -> bool:
    keys = settings.credential_keys
    return bool(keys is not None and keys.get_secret_value().strip() and settings.credential_key_id)


def enrollment_enabled(settings: Settings) -> bool:
    """Enrollment needs Gaia, the keys that seal the stored credential, no fixed credential, and not opting out."""
    return bool(
        settings.gaia_enroll
        and settings.gaia_url.strip()
        and credential_keys_set(settings)
        and not fixed_credential_set(settings)
    )


def build_service_identity(
    settings: Settings, gaia: GaiaClient, transport: httpx.AsyncBaseTransport | None = None
) -> ServiceIdentity:
    """The identity hands an enrolled or stored credential to `gaia`; `transport` replaces the network in tests."""

    def on_ready(credential: ServiceCredential) -> None:
        gaia.use_credential(credential)

    if fixed_credential_set(settings):
        return ServiceIdentity(on_ready, fixed=True)
    if not enrollment_enabled(settings):
        return ServiceIdentity(on_ready)
    token = settings.gaia_enrollment_token
    token_value = token.get_secret_value().strip() if token is not None else ""
    enroller = Enroller(
        GaiaEnrollmentClient(settings.gaia_url, settings.gaia_timeout_seconds, transport),
        settings.gaia_service_name,
        Secret(token_value) if token_value else None,
        poll_seconds=settings.gaia_enroll_poll_seconds,
        retry_seconds=settings.gaia_enroll_retry_seconds,
    )
    store = FileServiceCredentialStore(settings.data_dir / FILE_NAME, build_secret_box(settings))
    return ServiceIdentity(on_ready, store=store, enroller=enroller, retry_seconds=settings.gaia_enroll_retry_seconds)
