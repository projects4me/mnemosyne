"""Errors raised by the Gaia gateway; none of them ever carries a credential or token."""


class GaiaError(Exception):
    """A Gaia call failed; status is Gaia's HTTP status, or None when Gaia gave no answer."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class GaiaConfigError(GaiaError):
    """The Gaia URL, client id or client secret is not configured."""


class GaiaAuthError(GaiaError):
    """Gaia refused the service client: sign-in failed, a fresh token was still 401, or the call was 403."""


class GaiaUnavailable(GaiaError):
    """Gaia could not be reached, timed out, or answered 5xx/429 or an unreadable reply; worth retrying later."""


class GaiaRequestRejected(GaiaError):
    """Gaia refused the request itself (a 4xx other than 401/403/429)."""


class GaiaMalformedReply(GaiaUnavailable):
    """Gaia answered 2xx but a record in the reply is missing a field Mnemosyne needs or holds an impossible value."""
