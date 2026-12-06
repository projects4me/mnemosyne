"""CORS for the REST routes (D-016): only the origins in `MNEMOSYNE_CORS_ORIGINS`, never on `/mcp` or `/health`."""

from collections.abc import Collection

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

_NO_CORS_PREFIXES = ("/mcp", "/health")


class RestCors:
    """CORSMiddleware for every path except the ones that send no CORS headers."""

    def __init__(self, app: ASGIApp, allow_origins: Collection[str]) -> None:
        self._plain = app
        self._cors = CORSMiddleware(
            app,
            allow_origins=list(allow_origins),
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
            allow_credentials=False,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        plain = scope["type"] != "http" or any(
            path == item or path.startswith(f"{item}/") for item in _NO_CORS_PREFIXES
        )
        await (self._plain if plain else self._cors)(scope, receive, send)


def install_cors(app: FastAPI, origins: Collection[str]) -> None:
    """Adds CORS for `origins`; an empty list adds nothing, which keeps CORS off."""
    if origins:
        app.add_middleware(RestCors, allow_origins=list(origins))
