"""Regressions at the HTTP, MCP and source-index boundaries. No live requests."""

import asyncio
import json
from unittest.mock import Mock

import pytest

from agent.research import index_records
from src.clients import regulations_client as api

DOC = "FDA-2021-N-0270-0001"
DOCKET = "FDA-2021-N-0270"
RECORD = {"id": DOC, "attributes": {"title": "Example"}}


@pytest.fixture
def response(monkeypatch):
    item = Mock(status_code=200)
    monkeypatch.setattr(api, "API_KEY", "fixture")
    monkeypatch.setattr(api.requests, "get", Mock(return_value=item))
    return item


@pytest.mark.parametrize(
    ("lookup", "identifier"),
    [
        (api.get_document, DOC),
        (api.get_docket, DOCKET),
    ],
)
@pytest.mark.parametrize(
    "problem",
    [
        {},
        {"data": None},
        {"data": []},
        {"data": {}},
        {"data": {"attributes": {"title": "Missing ID"}}},
        {"data": {"id": "OTHER-2020-1234", "attributes": {"title": "Wrong ID"}}},
        {"data": {"id": "same"}},
        {"data": {"id": "same", "attributes": None}},
        {"data": {"id": "same", "attributes": {}}},
        {"data": {"id": "same", "attributes": []}},
        {"data": {"id": "same", "attributes": {"title": "  "}}},
        {
            "data": {
                "id": "same",
                "attributes": {"title": "Example", "withdrawn": "false"},
            }
        },
        {
            "data": {
                "id": "same",
                "type": "comments",
                "attributes": {"title": "Other resource"},
            }
        },
    ],
)
def test_bad_lookup_rejected(response, lookup, identifier, problem):
    data = problem.get("data")
    if isinstance(data, dict) and data.get("id") == "same":
        problem = {"data": {**data, "id": identifier}}
    response.json.return_value = problem
    with pytest.raises(api.InvalidRecordError):
        lookup(identifier)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"data": {}},
        {"data": None},
        {"data": [], "meta": {"totalElements": 1}},
        {"data": [RECORD, {}]},
        {"data": [{"id": "invalid", "attributes": {"title": "Example"}}]},
        {"data": [RECORD], "errors": [{"detail": "internal"}]},
    ],
)
def test_search_rejects_invalid_page(response, payload):
    response.json.return_value = payload
    with pytest.raises(api.InvalidRecordError):
        api.search_documents("test")


def test_mcp_issues_no_citation_for_bad_or_inconclusive_records(response):
    sdk = pytest.importorskip("mcp.client")
    if not hasattr(sdk, "Client"):
        pytest.skip("Requires MCP SDK 2")
    from src.server import mcp

    async def exercise():
        async with sdk.Client(mcp) as client:

            async def call(name, args, body):
                response.json.return_value = body
                item = await client.call_tool(name, args)
                assert not item.is_error
                return item.structured_content or json.loads(item.content[0].text)

            comment = "get_comment_requirements"
            args = {"document_id": DOC}
            for tool, params in [
                ("get_document_details", args),
                (comment, args),
                ("get_docket_details", {"docket_id": DOCKET}),
                ("search_rulemaking_documents", {"search_term": "test"}),
            ]:
                for body in [
                    {},
                    {
                        "data": {
                            "id": "OTHER-2020-1234",
                            "attributes": {"title": "Wrong"},
                        }
                    },
                ]:
                    result = await call(tool, params, body)
                    assert result["error_code"] == "INVALID_UPSTREAM_RECORD"
                    assert not index_records(result, 1, tool)
                    assert not result.get("source_url")
                    assert "accepting_comments" not in result

            for kind, identifier in [("document", DOC), ("docket", DOCKET)]:
                tool = f"get_{kind}_details"
                valid = await call(
                    tool,
                    {kind + "_id": identifier},
                    {
                        "data": {
                            "id": identifier,
                            "type": kind + "s",
                            "attributes": {"title": "Example"},
                        }
                    },
                )
                assert index_records(valid, 1, tool)["1.1"]["source_url"] == (
                    f"https://www.regulations.gov/{kind}/{identifier}"
                )

            empty = await call(
                "search_rulemaking_documents", {"search_term": "test"}, {"data": []}
            )
            assert empty["results"] == [] and "error_code" not in empty
            late = {
                "title": "Late submissions accepted",
                "withinCommentPeriod": False,
                "openForComment": True,
                "allowLateComments": True,
                "commentEndDate": "2021-05-27T00:00:00Z",
            }
            result = await call(
                comment, args, {"data": {"id": DOC, "attributes": late}}
            )
            assert result["status"] == "closed_late_comments_accepted"
            assert result["accepting_comments"] is True
            assert (
                result["comment_url"] == f"https://www.regulations.gov/commenton/{DOC}"
            )
            assert index_records(result, 1, comment)

            for fields in [
                {
                    "commentStartDate": "2020-01-01T00:00:00Z",
                    "commentEndDate": "2099-01-01T00:00:00Z",
                    "withinCommentPeriod": True,
                    "openForComment": False,
                },
                {},
                {"withinCommentPeriod": False},
                {"commentEndDate": "bad", "withinCommentPeriod": True},
                {"commentEndDate": "2021-01-01", "withinCommentPeriod": False},
                {
                    "commentEndDate": "2021-01-01T00:00:00Z",
                    "withinCommentPeriod": False,
                },
                {
                    "commentStartDate": None,
                    "commentEndDate": None,
                    "withinCommentPeriod": True,
                },
                {
                    "commentStartDate": None,
                    "commentEndDate": None,
                    "withinCommentPeriod": False,
                    "openForComment": True,
                },
            ]:
                result = await call(
                    comment,
                    args,
                    {"data": {"id": DOC, "attributes": {"title": "Example", **fields}}},
                )
                assert result["error_code"] == "INSUFFICIENT_EVIDENCE"
                assert not index_records(result, 1, comment)
                assert not {
                    "accepting_comments",
                    "comment_url",
                    "status",
                    "calculation",
                }.intersection(result)

            attrs = {
                "title": "Example",
                "commentStartDate": None,
                "commentEndDate": None,
                "withinCommentPeriod": False,
                "openForComment": False,
            }
            result = await call(
                comment, args, {"data": {"id": DOC, "attributes": attrs}}
            )
            assert result["status"] == "not_applicable"
            assert result["accepting_comments"] is False
            assert result["calculation"]["inputs"]["openForComment"] is False
            assert index_records(result, 1, comment)["1.1"]["source_url"].endswith(
                "/" + DOC
            )

    asyncio.run(exercise())
