"""The HTTP transport of the Gaia gateway: an authenticated request to /api/v1/<path> that signs in again
and retries once on a 401, and the mapping of a failed reply onto the errors in gaia_errors.

Tokens never appear in an error."""

from typing import Any

import httpx

from app.adapters.gaia_auth import GaiaAuth
from app.adapters.gaia_errors import GaiaAuthError, GaiaRequestRejected, GaiaUnavailable

API_PREFIX = "/api/v1/"


async def send(http: httpx.AsyncClient, auth: GaiaAuth, method: str, path: str, **kwargs: Any) -> httpx.Response:
    """Send the request with the service token; on a 401 sign in again once and retry."""
    url = auth.base_url + API_PREFIX + path
    token = await auth.token()
    response = await _request(http, method, url, path, token, **kwargs)
    if response.status_code == 401:
        await auth.invalidate(token)
        token = await auth.token()
        response = await _request(http, method, url, path, token, **kwargs)
        if response.status_code == 401:
            await auth.invalidate(token)
    return response


async def _request(
    http: httpx.AsyncClient, method: str, url: str, path: str, token: str, **kwargs: Any
) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.api+json"}
    try:
        return await http.request(method, url, headers=headers, **kwargs)
    except httpx.HTTPError as e:
        raise GaiaUnavailable(f"Gaia {method} {path} failed: {type(e).__name__}") from None


def raise_for_status(response: httpx.Response, method: str, path: str) -> None:
    """Raise the gaia_errors error for a 4xx/5xx reply: 401/403 auth, 5xx/429 unavailable, other 4xx rejected."""
    status = response.status_code
    if status < 400:
        return
    message = f"Gaia {method} {path} returned {status}"
    if status in (401, 403):
        raise GaiaAuthError(message, status)
    if status >= 500 or status == 429:
        raise GaiaUnavailable(message, status)
    raise GaiaRequestRejected(message, status)


def json_body(response: httpx.Response) -> dict[str, Any]:
    """The reply's JSON object; anything else is a fault on Gaia's side."""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise GaiaUnavailable(f"Gaia answered {response.status_code} without a JSON document", response.status_code)
    return payload
