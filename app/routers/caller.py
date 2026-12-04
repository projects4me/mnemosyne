"""require_caller: the FastAPI dependency every fact router uses to know who is calling (decision D-003).

No bearer token or an inactive one answers 401 `invalid_token`; when Gaia cannot be asked, 503 `gaia_unavailable`.
"""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.routers.errors import ApiError
from app.services.access import AccessUnavailable, Caller, CallerResolver, InvalidToken

_bearer = HTTPBearer(auto_error=False)
_CHALLENGE = {"WWW-Authenticate": 'Bearer error="invalid_token"'}


async def require_caller(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Caller:
    if credentials is None or not credentials.credentials.strip():
        raise ApiError(401, "invalid_token", "A bearer token is required.", _CHALLENGE)
    resolver: CallerResolver = request.app.state.caller_resolver
    try:
        return await resolver.resolve(credentials.credentials)
    except InvalidToken:
        raise ApiError(401, "invalid_token", "The token is not active.", _CHALLENGE) from None
    except AccessUnavailable:
        raise ApiError(503, "gaia_unavailable", "Access could not be checked; try again later.") from None


CurrentCaller = Annotated[Caller, Depends(require_caller)]
