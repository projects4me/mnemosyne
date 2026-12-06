"""Gaia gateway for Mnemosyne: the one class that talks to Gaia, as the `mnemosyne` service client.

- introspect(token): POST /api/v1/introspect (Gaia RBAC D-065), needs the token.introspect scope.
- list_changed(resource, since, overlap_seconds): every issue, comment, doc or doc content row modified since the
  cursor (minus the overlap), deleted rows included, in (dateModified, id) order; list_ai_projects(): the
  Projectai rows (D-010). Introspection also parses `readable` (D-011); a missing or malformed one is nothing readable.
- list_repositories(), list_projects(): every page of GET /api/v1/repository and /api/v1/project
  (repository.get, project.get scopes), reduced to the fields Mnemosyne uses.

Failures raise the errors in gaia_errors; a 401 signs in again and retries once. Neither the client secret
nor any token (the service's or the one being introspected) appears in a log line or an error.
"""

from typing import Any

import httpx

from app.adapters import gaia_records
from app.adapters import gaia_transport as transport
from app.adapters.gaia_auth import GaiaAuth
from app.adapters.gaia_errors import GaiaMalformedReply, GaiaUnavailable
from app.adapters.gaia_gateway import (
    ChangeCursor,
    ChangedRecord,
    GaiaAiProject,
    GaiaProject,
    GaiaRepository,
    Introspection,
)
from app.domain.service_credential import ServiceCredential

PAGE_SIZE = 100
# A safety stop against a Gaia that never ends the paging.
MAX_PAGES = 1000


class GaiaClient:
    """The HTTP gateway to Gaia."""

    def __init__(self, http: httpx.AsyncClient, auth: GaiaAuth) -> None:
        self._http = http
        self._auth = auth

    async def aclose(self) -> None:
        await self._http.aclose()

    def use_credential(self, credential: ServiceCredential) -> None:
        """Sign in with this credential from now on; called once Mnemosyne has its enrolled credential."""
        self._auth.use_credential(credential.client_id, credential.client_secret.reveal())

    async def introspect(self, token: str) -> Introspection:
        response = await transport.send(self._http, self._auth, "POST", "introspect", data={"token": token})
        transport.raise_for_status(response, "POST", "introspect")
        body = transport.json_body(response)
        if body.get("active") is not True:
            return Introspection(active=False)
        project_ids = body.get("projectIds")
        return Introspection(
            active=True,
            actor_type=_text(body.get("actorType")),
            sub=_text(body.get("sub")),
            project_ids=_string_ids(project_ids),
            readable=_readable(body.get("readable")),
        )

    async def list_changed(
        self, resource: str, since: ChangeCursor | None = None, overlap_seconds: int = 0
    ) -> list[ChangedRecord]:
        params = gaia_records.changed_params(resource, since, overlap_seconds)
        return [gaia_records.parse_changed(resource, i, a) for i, a in await self._list(resource, params)]

    async def list_ai_projects(self) -> list[GaiaAiProject]:
        return [gaia_records.parse_ai_project(i, a) for i, a in await self._list("projectai")]

    async def list_repositories(self) -> list[GaiaRepository]:
        return [
            GaiaRepository(
                id=record_id,
                workspace_id=_text(attrs.get("workspaceId")),
                project_id=_text(attrs.get("projectId")),
                url=_text(attrs.get("url")),
                base_branch=_text(attrs.get("baseBranch")),
            )
            for record_id, attrs in await self._list("repository")
        ]

    async def list_projects(self) -> list[GaiaProject]:
        return [
            GaiaProject(id=record_id, workspace_id=_text(attrs.get("workspaceId")))
            for record_id, attrs in await self._list("project")
        ]

    async def _list(self, resource: str, extra: dict[str, str] | None = None) -> list[tuple[str, dict[str, Any]]]:
        """Every record of the resource as (id, attributes), following Gaia's meta.links.next."""
        found: list[tuple[str, dict[str, Any]]] = []
        for page in range(1, MAX_PAGES + 1):
            response = await transport.send(
                self._http, self._auth, "GET", resource, params={**(extra or {}), "limit": PAGE_SIZE, "page": page}
            )
            transport.raise_for_status(response, "GET", resource)
            body = transport.json_body(response)
            data = body.get("data")
            if not isinstance(data, list):
                raise GaiaMalformedReply(f"Gaia answered GET {resource} without a data list", response.status_code)
            for item in data:
                record_id = item.get("id") if isinstance(item, dict) else None
                if not isinstance(record_id, str) or not record_id:
                    raise GaiaMalformedReply(
                        f"Gaia's {resource} list holds a record without an id", response.status_code
                    )
                attrs = item.get("attributes")
                found.append((record_id, attrs if isinstance(attrs, dict) else {}))
            if not _has_next(body):
                return found
        raise GaiaUnavailable(f"Gaia's {resource} list did not end after {MAX_PAGES} pages")


def _has_next(body: dict[str, Any]) -> bool:
    meta = body.get("meta")
    links = meta.get("links") if isinstance(meta, dict) else None
    following = links.get("next") if isinstance(links, dict) else None
    return isinstance(following, dict) and bool(following.get("href"))


def _text(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, str | int) or value == "":
        return None
    return str(value)


def _string_ids(value: Any) -> tuple[str, ...]:
    return tuple(v for v in value if isinstance(v, str) and v) if isinstance(value, list) else ()


def _readable(value: Any) -> dict[str, frozenset[str]]:
    """resource -> readable field names; anything but an object of string lists is skipped (fails closed)."""
    if not isinstance(value, dict):
        return {}
    return {
        name: frozenset(f for f in fields if isinstance(f, str) and f)
        for name, fields in value.items()
        if isinstance(name, str) and isinstance(fields, list)
    }
