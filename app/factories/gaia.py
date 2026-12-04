"""Builds the Gaia gateway from the settings."""

import httpx

from app.adapters.gaia_auth import GaiaAuth
from app.adapters.gaia_client import GaiaClient
from app.config import Settings


def build_gaia_client(settings: Settings) -> GaiaClient:
    """A client on its own connection pool; close it with aclose()."""
    http = httpx.AsyncClient(timeout=settings.gaia_timeout_seconds)
    auth = GaiaAuth(
        http,
        settings.gaia_url,
        settings.gaia_client_id,
        settings.gaia_client_secret.get_secret_value(),
    )
    return GaiaClient(http, auth)
