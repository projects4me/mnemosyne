"""MCP tools `mnemosyne_facts` and `mnemosyne_validate` at /mcp (docs/contract.md, MCP tools).

The same operations as REST, for the same caller: the bearer token goes through `require_caller` like every route,
the tools call the same use cases as the REST routes and return the same response bodies, and an error is a tool
error carrying the contract's `error.code`.
"""

from typing import Any

import anyio.to_thread
from fastapi import APIRouter, FastAPI, Request
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from pydantic import BaseModel
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from app.routers.caller import CurrentCaller
from app.routers.errors import ApiError
from app.routers.facts import answer_facts
from app.routers.validate import answer_validate
from app.services.access import Caller

_CALLER_KEY = "mnemosyne.caller"

router = APIRouter()


def _caller(ctx: Context[Any, Any, Request]) -> Caller:
    request = ctx.request_context.request
    if request is None:
        raise ToolError("invalid_token: A bearer token is required.")
    caller: Caller = request.scope[_CALLER_KEY]
    return caller


def _body(response: BaseModel) -> dict[str, Any]:
    return response.model_dump(mode="json", by_alias=True)


def build_mcp_server(app: FastAPI) -> FastMCP:
    """The MCP server; the tools run the app's use cases, the session manager is created for `/mcp`."""
    server = FastMCP("Mnemosyne", stateless_http=True, json_response=True)

    @server.tool(
        name="mnemosyne_facts",
        description="What is true about a subject, with sources and staleness, and candidate rules (hints only).",
    )
    async def mnemosyne_facts(
        subject: str, ctx: Context[Any, Any, Request], repository: str | None = None
    ) -> dict[str, Any]:
        caller = _caller(ctx)
        try:
            response = await anyio.to_thread.run_sync(answer_facts, app, caller, subject, repository)
        except ApiError as error:
            raise ToolError(f"{error.code}: {error.message}") from None
        return _body(response)

    @server.tool(name="mnemosyne_validate", description="Check a draft against the repositories' conventions.")
    async def mnemosyne_validate(
        draft: str, ctx: Context[Any, Any, Request], subject: str | None = None, repository: str | None = None
    ) -> dict[str, Any]:
        caller = _caller(ctx)
        try:
            response = await anyio.to_thread.run_sync(answer_validate, app, caller, draft, subject, repository)
        except ApiError as error:
            raise ToolError(f"{error.code}: {error.message}") from None
        return _body(response)

    server.streamable_http_app()  # creates the session manager the route and the lifespan use
    return server


class _Delegate(Response):
    """Hands the request to the MCP session manager, which writes the whole response itself."""

    def __init__(self, manager: StreamableHTTPSessionManager) -> None:
        super().__init__()
        self._manager = manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._manager.handle_request(scope, receive, send)


@router.api_route("/mcp", methods=["GET", "POST", "DELETE"], include_in_schema=False)
async def mcp_endpoint(request: Request, caller: CurrentCaller) -> Response:
    request.scope[_CALLER_KEY] = caller
    server: FastMCP = request.app.state.mcp_server
    return _Delegate(server.session_manager)
