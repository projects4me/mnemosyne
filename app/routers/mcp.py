"""The MCP tools at /mcp: facts, validate, learn, conflicts and search (docs/contract.md, MCP tools).

The same operations as REST, for the same caller: the bearer token goes through `require_caller` like every route,
the tools call the same use cases as the REST routes and return the same response bodies, and an error is a tool
error carrying the contract's `error.code`.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

import anyio.to_thread
from fastapi import APIRouter, FastAPI, Request
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from pydantic import BaseModel, Field, ValidationError
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from app.domain.feedback import Mode, Outcome
from app.routers.caller import CurrentCaller
from app.routers.conflicts import answer_conflicts
from app.routers.errors import INVALID_REQUEST_MESSAGE, ApiError
from app.routers.facts import answer_facts
from app.routers.learn import LearnRequest, answer_learn
from app.routers.search import answer_search
from app.routers.validate import answer_validate
from app.services.access import Caller
from app.services.search_service import DEFAULT_LIMIT, MAX_QUERY_CHARS, SOURCE_TYPES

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


def _search_schemas(max_limit: int) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """The search tool's bounds, shown in its input schema but enforced by the search service (as for REST), so an
    out-of-bounds value is refused with `invalid_request`; taken from the service and the configured limit."""
    query = {"minLength": 1, "maxLength": MAX_QUERY_CHARS, "description": "What to search for"}
    types = {
        "items": {"type": "string", "enum": list(SOURCE_TYPES)},
        "description": "Record types to search; omit for all",
    }
    limit = {"minimum": 1, "maximum": max_limit, "default": DEFAULT_LIMIT}
    return query, types, limit


def _run_now(refresh: Callable[[str], object], project_id: str) -> None:
    """MCP has no background task: the candidate-rule refresh runs in the tool's worker thread."""
    refresh(project_id)


def build_mcp_server(app: FastAPI, search_max_limit: int) -> FastMCP:
    """The MCP server; the tools run the app's use cases, the session manager is created for `/mcp`."""
    query_schema, types_schema, limit_schema = _search_schemas(search_max_limit)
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

    @server.tool(name="mnemosyne_learn", description="Take the outcome of a Clio suggestion.")
    async def mnemosyne_learn(
        suggestionId: str,
        projectId: str,
        docId: str,
        mode: Literal["ask", "review", "proactive"],
        outcome: Literal["accepted", "edited", "rejected", "expired"],
        grounded: bool,
        suggested: str,
        kept: str,
        ctx: Context[Any, Any, Request],
    ) -> dict[str, Any]:
        caller = _caller(ctx)
        try:
            body = LearnRequest(
                suggestion_id=suggestionId,
                project_id=projectId,
                doc_id=docId,
                mode=Mode(mode),
                outcome=Outcome(outcome),
                grounded=grounded,
                suggested=suggested,
                kept=kept,
            )
        except ValidationError:
            # REST's answer to a malformed body; never the pydantic text, which can echo the suggestion texts.
            raise ToolError(f"invalid_request: {INVALID_REQUEST_MESSAGE}") from None
        try:
            response = await anyio.to_thread.run_sync(answer_learn, app, caller, body, _run_now)
        except ApiError as error:
            raise ToolError(f"{error.code}: {error.message}") from None
        return _body(response)

    @server.tool(name="mnemosyne_conflicts", description="Where Gaia records and the code disagree about a subject.")
    async def mnemosyne_conflicts(
        subject: str, ctx: Context[Any, Any, Request], repository: str | None = None
    ) -> dict[str, Any]:
        caller = _caller(ctx)
        try:
            response = await anyio.to_thread.run_sync(answer_conflicts, app, caller, subject, repository)
        except ApiError as error:
            raise ToolError(f"{error.code}: {error.message}") from None
        return _body(response)

    @server.tool(name="mnemosyne_search", description="Search the Gaia issues, comments and docs you can see.")
    async def mnemosyne_search(
        q: Annotated[str, Field(json_schema_extra=query_schema)],
        ctx: Context[Any, Any, Request],
        types: Annotated[list[str] | None, Field(json_schema_extra=types_schema)] = None,
        limit: Annotated[int | None, Field(json_schema_extra=limit_schema)] = None,
    ) -> dict[str, Any]:
        caller = _caller(ctx)
        try:
            response = await anyio.to_thread.run_sync(answer_search, app, caller, q, types, limit)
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
