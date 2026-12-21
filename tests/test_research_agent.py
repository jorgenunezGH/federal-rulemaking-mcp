"""Offline protocol integration. Scripted replies never count as model scores."""

import asyncio
import csv
import json

import pytest

from agent.research import index_records, resolve
from agent.run import DATA, run

DOC = "FDA-2021-N-0270-0001"
URL = "https://www.regulations.gov/document/" + DOC


def test_historical_scores():
    with DATA.with_name("results.csv").open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 22
    assert all(row["tool_selection_accuracy"] == "" for row in rows)
    assert next(row for row in rows if row["scenario_id"] == "S10")["latency_sec"] == ""


@pytest.mark.parametrize("simulate_failure", [False, True])
def test_golden_run(tmp_path, monkeypatch, simulate_failure):
    sdk = pytest.importorskip("mcp.client")
    if not hasattr(sdk, "Client"):
        pytest.skip("Requires MCP SDK 2")
    from mcp.client import Client

    from src import server

    monkeypatch.setattr(
        server,
        "get_document",
        lambda identifier: {
            "data": {
                "id": identifier,
                "attributes": {"title": "Test document", "agencyId": "private-token"},
            }
        },
    )
    monkeypatch.setattr(
        server,
        "search_documents",
        lambda **kwargs: {
            "data": [
                {
                    "id": DOC,
                    "attributes": {
                        "title": "Test document",
                        "agencyId": "private-token",
                    },
                }
            ]
        },
    )
    seen = []

    async def ask(messages, tools):
        if len(messages) == 2:
            seen.append(messages[1]["content"])
        if simulate_failure and len(seen) == 1:
            raise RuntimeError("private-token")
        if len(seen) == 2:
            if len(messages) == 2:
                name, args = "search_rulemaking_documents", {"search_term": "test"}
            elif len(messages) == 4:
                name = "get_document_details"
                args = {
                    "document_id": json.loads(messages[-1]["content"])["records"][
                        "1.1"
                    ]["document_id"]
                }
            else:
                return "mock", {
                    "content": json.dumps(
                        {
                            "status": "answered",
                            "claims": [
                                {
                                    "value": "Test document",
                                    "record": "2.1",
                                    "field": "title",
                                }
                            ],
                        }
                    )
                }
            return "mock", {
                "tool_calls": [
                    {
                        "type": "function",
                        "id": name,
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                ]
            }
        return "mock", {"content": '{"status":"declined","reason":"out_of_scope"}'}

    async def exercise():
        async with Client(server.mcp) as client:
            return await run(client, ask, "mock", tmp_path, ("private-token",))

    assert asyncio.run(exercise()) == int(simulate_failure)
    content = next(tmp_path.glob("*.jsonl")).read_text()
    assert "private-token" not in content
    traces = [json.loads(line) for line in content.splitlines()]
    with DATA.open(encoding="utf-8-sig") as file:
        assert seen == [row["query"] for row in csv.DictReader(file)]
    assert len(traces) == 12
    if simulate_failure:
        assert traces[0]["error"] == "RuntimeError"
    else:
        assert all(t["status"] != "error" for t in traces)
    assert traces[1]["status"] == "answered", traces[1]
    claim = traces[1]["answer"]["claims"][0]
    assert claim["source_url"] == URL
    assert claim["values"] == {"title": "Test document"}
    assert traces[1]["calls"][1]["response"]["agency_id"] == "[REDACTED]"
    assert traces[1]["calls"][1]["arguments"] == {"document_id": DOC}
    assert all(t["status"] == "declined" and not t["calls"] for t in traces[2:])


@pytest.mark.parametrize(
    "record,field", [("2.1", "title"), ("1.1", "made_up"), ("1.1", "source_url")]
)
def test_reject_invalid_evidence(record, field):
    data = {"document_id": DOC, "source_url": URL, "title": "Example"}
    records = index_records(data, 1, "get_document_details")
    with pytest.raises((KeyError, ValueError)):
        resolve(
            json.dumps(
                {
                    "status": "answered",
                    "claims": [{"value": "Example", "record": record, "field": field}],
                }
            ),
            records,
        )
    data["source_url"] = URL + "-other"
    assert not index_records(data, 1, "get_document_details")


def test_model_request(monkeypatch):
    from unittest.mock import Mock

    from agent.research import complete

    response = Mock()
    response.json.return_value = {
        "model": "resolved",
        "choices": [{"finish_reason":"stop","message": {"content": "{}"}}],
    }
    post = Mock(return_value=response)
    monkeypatch.setattr("agent.research.requests.post", post)
    assert complete([], [], "requested", "test-key") == ("resolved", {"content": "{}"})
    payload = post.call_args.kwargs["json"]
    assert payload["store"] is False
    assert payload["response_format"] == {"type": "json_object"}
    assert "test-key" not in json.dumps(payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("status", "open"),
        ("comment_end_date", "2030-05-01"),
        ("comment_start_date", "2030-05-01"),
        ("accepting_comments", 0),
        ("status", None),
        ("title", "Invented title"),
    ],
)
def test_unsupported_facts_fail_closed(field, value):
    record = {
        "status": "closed",
        "comment_end_date": None,
        "comment_start_date": "2020-05-01",
        "accepting_comments": False,
        "title": "Original",
        "source_url": URL,
    }
    claim = {"record": "1.1", "field": field, "value": value}
    with pytest.raises(ValueError, match="Contradicted|Insufficient"):
        resolve(json.dumps({"status": "answered", "claims": [claim]}), {"1.1": record})


def test_no_prose_can_override_a_valid_field():
    claim = {
        "record": "1.1",
        "field": "status",
        "value": "closed",
        "text": "Comments remain open through May 2030",
    }
    with pytest.raises(ValueError):
        resolve(
            json.dumps({"status": "answered", "claims": [claim]}),
            {"1.1": {"status": "closed", "source_url": URL}},
        )


def test_explicit_null_is_only_evidence_of_a_null_field():
    claim = {"record": "1.1", "field": "comment_end_date", "value": None}
    answer = resolve(
        json.dumps({"status": "answered", "claims": [claim]}),
        {"1.1": {"comment_end_date": None, "source_url": URL}},
    )
    assert answer["claims"][0]["verification"] == "reported_null"
    assert answer["claims"][0]["text"] == "comment_end_date = null"


def test_error_boundary_and_replay(tmp_path, monkeypatch):
    from datetime import datetime
    from unittest.mock import Mock

    sdk = pytest.importorskip("mcp.client")
    if not hasattr(sdk, "Client"):
        pytest.skip("Requires MCP SDK 2")
    from mcp.client import Client

    from src import server
    from src.clients import regulations_client
    from src.comment_status import resolve_comment_status

    attrs = {
        "commentStartDate": "2020-01-01T00:00:00Z",
        "commentEndDate": "2021-01-01T00:00:00Z",
        "withinCommentPeriod": True,
        "withdrawn": False,
        "allowLateComments": None,
    }
    secret = "synthetic-diagnostic-marker"
    response = Mock(status_code=503, text=secret)
    monkeypatch.setattr(regulations_client, "API_KEY", "fixture")
    monkeypatch.setattr(regulations_client.requests, "get", Mock(return_value=response))
    actions = [
        ("search_rulemaking_documents", {"search_term": "research"}),
        ("get_document_details", {"document_id": DOC}),
        ("get_docket_details", {"docket_id": "FDA-2021-N-0270"}),
        ("get_comment_requirements", {"document_id": DOC}),
    ]
    observed = []

    async def ask(messages, tools):
        observed.append(json.dumps(messages))
        if len(messages) == 2:
            return "mock", {
                "tool_calls": [
                    {
                        "type": "function",
                        "id": name,
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                    for name, args in actions
                ]
            }
        return "mock", {"content": '{"status":"abstained","reason":"unavailable"}'}

    async def exercise():
        async with Client(server.mcp) as client:
            assert await run(client, ask, "mock", tmp_path) == 0
            response.status_code = 200
            response.json.return_value = {
                "data": {"id": DOC, "attributes": {"title": "Example", **attrs}}
            }
            item = await client.call_tool(
                "get_comment_requirements", {"document_id": DOC}
            )
            return item.structured_content or json.loads(item.content[0].text)

    row = asyncio.run(exercise())
    traces = next(tmp_path.glob("*.jsonl")).read_text()
    assert secret not in traces and all(secret not in msg for msg in observed)
    calls = json.loads(traces.splitlines()[0])["calls"]
    assert len(calls) == 4
    for call in calls:
        assert call["response"]["error_code"] == "UPSTREAM_ERROR"
        assert call["response"]["http_status"] == 503
    evidence = row["calculation"]
    assert evidence["inputs"] == attrs
    assert evidence["version"] == "comment-status-v3"
    reference = datetime.fromisoformat(evidence["evaluated_at_utc"])
    assert reference.utcoffset().total_seconds() == 0
    replay = resolve_comment_status(evidence["inputs"], reference)
    assert replay == (
        row["status"],
        row["summary"],
        row["days_remaining"],
        row["days_since_closed"],
    )
    assert row["status"] == "open" and row["days_remaining"] == 0
