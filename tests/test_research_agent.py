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
            "data": {"id": identifier, "attributes": {"title": "Test document"}}
        },
    )
    monkeypatch.setattr(
        server,
        "search_documents",
        lambda **kwargs: {
            "data": [{"id": DOC, "attributes": {"title": "Test document"}}]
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
                                    "text": "Test document",
                                    "record": "2.1",
                                    "fields": ["title"],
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
        return "mock", {"content": '{"status":"declined","reason":"private-token"}'}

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
                    "claims": [
                        {"text": "Example", "record": record, "fields": [field]}
                    ],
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
        "choices": [{"message": {"content": "{}"}}],
    }
    post = Mock(return_value=response)
    monkeypatch.setattr("agent.research.requests.post", post)
    assert complete([], [], "requested", "test-key") == ("resolved", {"content": "{}"})
    payload = post.call_args.kwargs["json"]
    assert payload["store"] is False
    assert payload["response_format"] == {"type": "json_object"}
    assert "test-key" not in json.dumps(payload)
