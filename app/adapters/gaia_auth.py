"""Gaia sign-in for Mnemosyne: the OAuth client_credentials grant as the `mnemosyne` service client.

The token is cached until shortly before it expires. The secret is never logged, never put in an error
message and never shown by repr().
"""

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

from app.adapters.gaia_errors import GaiaAuthError, GaiaConfigError, GaiaUnavailable

logger = logging.getLogger(__name__)

TOKEN_PATH = "/api/v1/token"
# Sign in again this long before the token expires, so a request never goes out with a token about to lapse.
REFRESH_MARGIN_SECONDS = 60.0
DEFAULT_LIFETIME_SECONDS = 3600.0


class GaiaAuth:
    """Owns one Gaia service token: signs in, caches it and signs in again before expiry or after a 401."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        base_url: str,
        client_id: str,
        client_secret: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = http
        self._base_url = base_url.strip().rstrip("/")
        self._client_id = client_id.strip()
        self._client_secret = client_secret.strip()
        self._clock = clock
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    @property
    def base_url(self) -> str:
        return self._base_url

    def __repr__(self) -> str:
        return f"GaiaAuth(base_url={self._base_url!r}, client_id={self._client_id!r})"

    def use_credential(self, client_id: str, client_secret: str) -> None:
        """Sign in as this client from now on (an enrolled credential); the cached token is dropped."""
        self._client_id = client_id.strip()
        self._client_secret = client_secret.strip()
        self._token = None
        self._expires_at = 0.0

    async def token(self) -> str:
        """A valid access token, signing in when there is none or it is about to expire."""
        async with self._lock:
            if self._token is None or self._clock() >= self._expires_at:
                self._token = await self._sign_in()
            return self._token

    async def invalidate(self, token: str) -> None:
        """Drop the token Gaia refused (401), unless a concurrent request already replaced it."""
        async with self._lock:
            if self._token == token:
                self._token = None

    async def _sign_in(self) -> str:
        if not self._base_url or not self._client_id or not self._client_secret:
            raise GaiaConfigError("The Gaia URL, client id and client secret must be set to sign in to Gaia")
        if not self._base_url.startswith(("http://", "https://")):
            raise GaiaConfigError("The Gaia URL must start with http:// or https://")
        form = {
            "grant_type": "client_credentials",
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        try:
            response = await self._http.post(self._base_url + TOKEN_PATH, data=form)
        except httpx.InvalidURL:
            raise GaiaConfigError("The Gaia URL is not a valid URL") from None
        except httpx.HTTPError as e:
            raise GaiaUnavailable(f"Gaia sign-in failed: {type(e).__name__}") from None
        if response.status_code >= 500 or response.status_code == 429:
            raise GaiaUnavailable(f"Gaia sign-in failed ({response.status_code})", response.status_code)
        payload = _json_object(response)
        if payload is None and response.status_code == 200:
            raise GaiaUnavailable("Gaia sign-in answered with an unreadable reply", 200)
        payload = payload or {}
        token = payload.get("access_token")
        if response.status_code != 200 or not isinstance(token, str) or not token:
            # Only Gaia's error code: never the request, which holds the secret.
            reason = payload.get("error") or "no access token"
            raise GaiaAuthError(
                f"Gaia sign-in as {self._client_id} failed ({response.status_code}): {str(reason)[:100]}",
                response.status_code,
            )
        lifetime = _lifetime(payload.get("expires_in"))
        self._expires_at = self._clock() + max(lifetime - REFRESH_MARGIN_SECONDS, lifetime / 2)
        logger.info("Signed in to Gaia as %s; the token is valid for %ss", self._client_id, lifetime)
        return token


def _lifetime(expires_in: Any) -> float:
    try:
        value = float(expires_in)
    except (TypeError, ValueError):
        return DEFAULT_LIFETIME_SECONDS
    return value if value > 0 else DEFAULT_LIFETIME_SECONDS


def _json_object(response: httpx.Response) -> dict[str, Any] | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None
