import logging
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from app.adapters.gaia_errors import GaiaMalformedReply, GaiaUnavailable
from app.adapters.gaia_gateway import ChangeCursor
from tests.test_gaia_gateway import SECRET, TOKEN, FakeGaia, make

ISSUE = "/api/v1/issue"


@pytest.fixture
def gaia() -> FakeGaia:
    return FakeGaia()


def row(record_id: str, **attrs: Any) -> dict[str, Any]:
    base = {"projectId": "p1", "dateModified": "2026-12-05 10:00:00", "deleted": 0}
    return {"id": record_id, "attributes": {**base, **attrs}}


def reply(rows: list[Any], more: bool = False) -> httpx.Response:
    links: dict[str, Any] = {"next": {"href": "/x?page=2"}} if more else {}
    return httpx.Response(200, json={"data": rows, "meta": {"links": links}})


def query_of(request: httpx.Request) -> dict[str, list[str]]:
    return parse_qs(request.url.query.decode())


async def test_issue_rows_page_with_equal_date_modified_across_pages(gaia: FakeGaia) -> None:
    pages = {
        "1": reply([row("a", subject="S1", description="D1"), row("b", subject="S2")], more=True),
        "2": reply([row("c", subject="S3")]),
    }
    gaia.handlers[ISSUE] = lambda r: pages[query_of(r)["page"][0]]
    client, _ = make(gaia)
    records = await client.list_changed("issue")
    assert [r.id for r in records] == ["a", "b", "c"]
    assert {r.date_modified for r in records} == {"2026-12-05 10:00:00"}
    assert records[0].fields == {"subject": "S1", "description": "D1"}
    assert records[1].fields == {"subject": "S2", "description": None}
    assert records[0].project_id == "p1" and records[0].parent_id is None


async def test_query_sorts_by_date_then_id_and_applies_cursor_with_overlap(gaia: FakeGaia) -> None:
    gaia.handlers[ISSUE] = lambda r: reply([])
    client, _ = make(gaia)
    await client.list_changed("issue", ChangeCursor("2026-12-05 10:00:30", "a"), overlap_seconds=60)
    q = query_of(next(r for r in gaia.requests if r.url.path == ISSUE))
    assert q["sort"] == ["Issue.dateModified,Issue.id"]
    assert q["order"] == ["ASC"]
    assert q["query"] == ["((Issue.dateModified >: '2026-12-05 09:59:30'))"]


async def test_cursor_without_overlap_is_used_as_is_and_iso_t_format_is_kept(gaia: FakeGaia) -> None:
    gaia.handlers[ISSUE] = lambda r: reply([])
    client, _ = make(gaia)
    await client.list_changed("issue", ChangeCursor("2026-12-05T10:00:30", "a"))
    await client.list_changed("issue", ChangeCursor("2026-12-05T10:00:30", "a"), overlap_seconds=30)
    queries = [query_of(r)["query"][0] for r in gaia.requests if r.url.path == ISSUE]
    assert queries == [
        "((Issue.dateModified >: '2026-12-05T10:00:30'))",
        "((Issue.dateModified >: '2026-12-05T10:00:00'))",
    ]


async def test_cursor_that_is_not_a_timestamp_is_a_typed_error(gaia: FakeGaia) -> None:
    client, _ = make(gaia)
    with pytest.raises(GaiaMalformedReply):
        await client.list_changed("issue", ChangeCursor("yesterday", "a"), overlap_seconds=5)


@pytest.mark.parametrize("overlap", [0, 30])
async def test_hostile_cursor_never_reaches_the_query(gaia: FakeGaia, overlap: int) -> None:
    client, _ = make(gaia)
    with pytest.raises(GaiaMalformedReply):
        await client.list_changed("issue", ChangeCursor("x') OR ('1' = '1", "a"), overlap_seconds=overlap)


async def test_no_cursor_sends_no_query_filter_for_issues(gaia: FakeGaia) -> None:
    gaia.handlers[ISSUE] = lambda r: reply([])
    client, _ = make(gaia)
    await client.list_changed("issue")
    assert "query" not in query_of(next(r for r in gaia.requests if r.url.path == ISSUE))


async def test_deleted_rows_are_returned_flagged(gaia: FakeGaia) -> None:
    gaia.handlers[ISSUE] = lambda r: reply(
        [row("a", deleted=1), row("b", deleted="0"), row("c", deleted=True), row("d", deleted=None)]
    )
    client, _ = make(gaia)
    records = await client.list_changed("issue")
    assert [r.deleted for r in records] == [True, False, True, False]


async def test_comments_are_limited_to_issues_and_carry_their_issue(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/comment"] = lambda r: reply(
        [{"id": "c1", "attributes": {"comment": "text", "relatedId": 5301, "dateModified": "2026-12-05 10:00:00"}}]
    )
    client, _ = make(gaia)
    (record,) = await client.list_changed("comment", ChangeCursor("2026-12-05 10:00:00", "c0"))
    assert record.project_id is None and record.parent_id == "5301"
    assert record.fields == {"comment": "text"}
    query = query_of(next(r for r in gaia.requests if r.url.path == "/api/v1/comment"))["query"][0]
    assert query.startswith("((Comment.relatedTo : issues) AND (Comment.dateModified >:")


async def test_doc_and_doccontent_rows(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/doc"] = lambda r: reply([row("d1", title="T")])
    gaia.handlers["/api/v1/doccontent"] = lambda r: reply([row("x1", docId="d1", plainText="body", html="<p>body</p>")])
    client, _ = make(gaia)
    (doc,) = await client.list_changed("doc")
    (content,) = await client.list_changed("doccontent")
    assert doc.fields == {"title": "T"}
    assert (content.parent_id, content.project_id, content.fields) == (
        "d1",
        "p1",
        {"plainText": "body", "html": "<p>body</p>"},
    )


async def test_unknown_resource_is_refused(gaia: FakeGaia) -> None:
    client, _ = make(gaia)
    with pytest.raises(ValueError):
        await client.list_changed("user")


@pytest.mark.parametrize(
    "attrs",
    [
        {"projectId": None},
        {"projectId": ""},
        {"projectId": True},
        {"dateModified": None},
        {"deleted": "maybe"},
        {"deleted": 2},
    ],
)
async def test_malformed_attributes_are_typed_errors(gaia: FakeGaia, attrs: dict[str, Any]) -> None:
    gaia.handlers[ISSUE] = lambda r: reply([row("a", **attrs)])
    client, _ = make(gaia)
    with pytest.raises(GaiaMalformedReply):
        await client.list_changed("issue")


async def test_row_without_attributes_object_is_a_typed_error(gaia: FakeGaia) -> None:
    gaia.handlers[ISSUE] = lambda r: reply([{"id": "a", "attributes": ["x"]}])
    client, _ = make(gaia)
    with pytest.raises(GaiaMalformedReply):
        await client.list_changed("issue")


@pytest.mark.parametrize("body", [{"data": {"id": "a"}}, {"data": [["a"]]}, {"data": [{"attributes": {}}]}, {}])
async def test_malformed_payloads_are_typed_errors(gaia: FakeGaia, body: dict[str, Any]) -> None:
    gaia.handlers[ISSUE] = lambda r: httpx.Response(200, json=body)
    client, _ = make(gaia)
    with pytest.raises(GaiaMalformedReply):
        await client.list_changed("issue")


async def test_a_list_body_instead_of_an_object_is_unavailable(gaia: FakeGaia) -> None:
    gaia.handlers[ISSUE] = lambda r: httpx.Response(200, json=[row("a")])
    client, _ = make(gaia)
    with pytest.raises(GaiaUnavailable):
        await client.list_changed("issue")


async def test_ai_projects(gaia: FakeGaia) -> None:
    gaia.handlers["/api/v1/projectai"] = lambda r: reply(
        [
            row("a", enabled=1),
            row("b", enabled=False, deleted=1),
            row("c", enabled="true"),
            row("d", enabled="0"),
        ]
    )
    client, _ = make(gaia)
    rows = await client.list_ai_projects()
    assert [(r.id, r.project_id, r.enabled, r.deleted) for r in rows] == [
        ("a", "p1", True, False),
        ("b", "p1", False, True),
        ("c", "p1", True, False),
        ("d", "p1", False, False),
    ]


@pytest.mark.parametrize(
    "attrs",
    [{"enabled": None}, {"enabled": [1]}, {"enabled": 2}, {"projectId": None}, {"deleted": 1.0}, {"dateModified": 5}],
)
async def test_malformed_ai_project_is_a_typed_error(gaia: FakeGaia, attrs: dict[str, Any]) -> None:
    gaia.handlers["/api/v1/projectai"] = lambda r: reply([row("a", **{"enabled": 1, **attrs})])
    client, _ = make(gaia)
    with pytest.raises(GaiaMalformedReply):
        await client.list_ai_projects()


async def introspect(gaia: FakeGaia, body: dict[str, Any]) -> Any:
    gaia.handlers["/api/v1/introspect"] = lambda r: httpx.Response(200, json=body)
    client, _ = make(gaia)
    return await client.introspect("caller")


async def test_introspection_parses_readable(gaia: FakeGaia) -> None:
    readable = {"Issue": ["subject", "description", 3, ""], "Doc": [], "Bad": "x", "Comment": ["comment"]}
    result = await introspect(gaia, {"active": True, "readable": readable})
    assert result.readable == {
        "Issue": frozenset({"subject", "description"}),
        "Doc": frozenset(),
        "Comment": frozenset({"comment"}),
    }


@pytest.mark.parametrize("readable", [None, "Issue", ["Issue"], 5])
async def test_introspection_without_a_usable_readable_means_nothing_readable(gaia: FakeGaia, readable: Any) -> None:
    body: dict[str, Any] = {"active": True, "projectIds": ["p1"]}
    if readable is not None:
        body["readable"] = readable
    assert (await introspect(gaia, body)).readable == {}
    assert (await introspect(gaia, {"active": True})).readable == {}


async def test_inactive_introspection_has_nothing_readable(gaia: FakeGaia) -> None:
    assert (await introspect(gaia, {"active": False, "readable": {"Issue": ["subject"]}})).readable == {}


async def test_no_token_in_logs_or_errors_when_a_record_is_malformed(
    gaia: FakeGaia, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    gaia.handlers[ISSUE] = lambda r: reply([row("a", projectId=None)])
    client, _ = make(gaia)
    with pytest.raises(GaiaMalformedReply) as e:
        await client.list_changed("issue")
    text = caplog.text + str(e.value)
    assert SECRET not in text and TOKEN not in text
