"""Negative-path tests for the v0.3 paired report and JSON boundaries."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from agent import evaluate
from agent.research import parse_answer, resolve
from agent.run import attempt
from agent.scoring import DOC, FDA, MISSING, score, summarize


@pytest.mark.parametrize(
    "raw",
    [
        '{"status":"answered","status":"declined","reason":"out_of_scope"}',
        '{"status":"answered","claims":[{"record":"1.1","field":"is_rulemaking","value":true,"value":false}]}',
        r'{"status":"answered","claims":[{"record":"1.1","field":"x","value":true,"\u0076alue":false}]}',
    ],
)
def test_duplicate_answer_keys(raw):
    for parser in (
        parse_answer,
        lambda raw: resolve(
            raw, {"1.1": {"is_rulemaking": False, "x": False, "source_url": "fixture"}}
        ),
    ):
        with pytest.raises(ValueError, match="Duplicate"):
            parser(raw)


def test_duplicate_argument_is_rejected_before_dispatch():
    client = Mock(call_tool=AsyncMock())
    ask = AsyncMock(
        return_value=(
            "mock",
            {
                "tool_calls": [
                    {
                        "id": "a",
                        "function": {
                            "name": DOC,
                            "arguments": '{"document_id":"first","document_id":"second"}',
                        },
                    }
                ]
            },
        )
    )
    trace = {"started": "test", "models": [], "calls": []}
    status = asyncio.run(attempt("test", client, [], ask, trace, str, "test"))
    client.call_tool.assert_not_awaited()
    assert status == "error" and trace["error"] == "DuplicateKeyError"
    assert not trace["final_response_complete"]


def test_pair_integrity_and_timeout(tmp_path, monkeypatch):
    async def discover(client):
        return [{"type": "function"}]

    monkeypatch.setattr(evaluate, "discover", discover)
    client = Mock(
        call_tool=AsyncMock(
            return_value=Mock(
                is_error=False,
                structured_content={
                    "document_id": FDA,
                    "source_url": "https://www.regulations.gov/document/" + FDA,
                    "fr_citation": "86 FR 17165",
                },
            )
        )
    )
    query = evaluate.questions()[4]

    async def ask(messages, tools):
        if messages[1]["content"] == query:
            if tools:
                if len(messages) > 2:
                    raise TimeoutError()
                return "mock", {
                    "tool_calls": [
                        {
                            "id": "a",
                            "function": {
                                "name": DOC,
                                "arguments": json.dumps({"document_id": FDA}),
                            },
                        }
                    ]
                }
            return "mock", {
                "content": json.dumps(
                    {
                        "status": "answered",
                        "claims": [
                            {
                                "record": FDA,
                                "field": "fr_citation",
                                "value": "86 FR 17165",
                            }
                        ],
                    }
                )
            }
        return "mock", {"content": '{"status":"abstained","reason":"unavailable"}'}

    report = asyncio.run(evaluate.evaluate(client, ask, "mock", tmp_path))
    assert report["fixed_delta_percentage_points"] is None
    assert report["modes"]["mcp"]["fixed_attempts"] == 8
    assert report["modes"]["mcp"]["operational_completions"] == 11
    folder = tmp_path / report["run_id"]
    assert report["comparison_suppressed_reason"] in (folder / "report.md").read_text()
    rows = [
        json.loads(line) for line in (folder / "traces.jsonl").read_text().splitlines()
    ]
    failed = next(r for r in rows if r["status"] == "error")
    assert failed["models"] == ["mock"] and not failed["final_response_complete"]


def test_repeatability_distinguishes_outcomes_and_evidence():
    rows = []
    for i, (code, http) in enumerate([("NOT_FOUND", 404), ("UPSTREAM_ERROR", 503)], 1):
        row = {
            "mode": "mcp",
            "question_id": "G009",
            "trial": i,
            "status": "abstained",
            "seconds": 1,
            "answer": {"reason": "not_found"},
            "final_response_complete": True,
            "calls": [
                {
                    "tool": DOC,
                    "arguments": {"document_id": MISSING},
                    "response": {"error_code": code, "http_status": http},
                }
            ],
        }
        row["score"] = score(row)
        rows.append(row)
    stats = summarize(rows)["mcp"]
    assert stats["consistent_questions"] == 1
    assert stats["consistent_outcomes"] == 0
    assert stats["consistent_evidence"] == 0
    assert stats["operational_completions"] == 1
    assert stats["reliable_passes"] == 0


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b'{"model":"a","model":"b","choices":[]}', "Duplicate"),
        (
            b'{"model":"a","choices":[{"message":{"content":"{}"},"finish_reason":"length"}]}',
            "Incomplete",
        ),
    ],
)
def test_reject_ambiguous_or_truncated_completion(monkeypatch, body, reason):
    import requests

    from agent.research import complete

    response = requests.Response()
    response.status_code = 200
    response._content = body
    monkeypatch.setattr(requests, "post", Mock(return_value=response))
    with pytest.raises(ValueError, match=reason):
        complete([], [], "mock", "fixture")


def test_evidence_tracks_record_changes_but_ignores_clocks():
    from agent.scoring import evidence_digest

    call = {
        "tool": DOC,
        "arguments": {"document_id": FDA},
        "response": {"document_id": FDA, "calculation": {"evaluated_at_utc": "first"}},
    }
    original = evidence_digest([call])
    call["retrieved"] = "later"
    call["response"]["calculation"]["evaluated_at_utc"] = "later"
    assert evidence_digest([call]) == original
    call["response"]["document_id"] = MISSING
    assert evidence_digest([call]) != original


def test_ambiguous_government_record_is_sanitized(monkeypatch):
    import requests

    from src.clients import regulations_client as client

    response = requests.Response()
    response.status_code = 200
    response._content = b'{"data":{"attributes":{"title":"private","title":"second"}}}'
    monkeypatch.setattr(requests, "get", Mock(return_value=response))
    monkeypatch.setattr(client, "API_KEY", "fixture")
    validate = Mock()
    monkeypatch.setattr(client, "validate_payload", validate)
    with pytest.raises(client.RegulationsClientError) as exc:
        client.get_document(FDA)
    validate.assert_not_called()
    assert str(exc.value) == "Government data unavailable."
