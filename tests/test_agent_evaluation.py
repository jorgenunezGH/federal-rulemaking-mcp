"""Controlled predictions and HTTP fixtures only. No live evaluation scores."""

import asyncio
import json
from unittest.mock import Mock

import pytest

from agent import evaluate
from agent.research import complete
from agent.scoring import DOC, EERE, FAA, FDA, MISSING, score


def prediction(q, assertions):
    return {
        "question_id": q,
        "mode": "baseline",
        "as_of": "2026-09-01T00:00:00Z",
        "status": "answered",
        "calls": [],
        "answer": {
            "claims": [
                {"record": source, "field": field, "value": value}
                for source, field, value in assertions
            ]
        },
    }


@pytest.mark.parametrize(
    ("q", "claims"),
    [
        (
            "G002",
            [
                (FDA, "comment_end_date", "2021-05-27T00:00:00Z"),
                (FDA, "status", "closed_late_comments_accepted"),
            ],
        ),
        (
            "G003",
            [
                (FAA, "docket_id", "FAA-2026-9967"),
                ("FAA-2026-9967", "is_rulemaking", True),
                ("FAA-2026-9967", "rin", "2120-AA66"),
            ],
        ),
        ("G005", [(FDA, "fr_citation", "86 FR 17165")]),
        ("G006", [("FDA-2021-N-0270", "is_rulemaking", False)]),
        ("G007", [(EERE, "status", "not_applicable")]),
    ],
)
def test_fixed_reference(q, claims):
    assert score(prediction(q, claims))["outcome"] == "pass"
    assert score(prediction(q, claims[:-1]))["outcome"] == "fail"
    assert score(prediction(q, claims + [(FAA, "invented", True)]))["outcome"] == "fail"


def test_negative_cases():
    assert (
        score(prediction("G006", [("FDA-2021-N-0270", "is_rulemaking", 0)]))["outcome"]
        == "fail"
    )
    assert (
        score(prediction("G005", [(FAA, "fr_citation", "86 FR 17165")]))["outcome"]
        == "fail"
    )
    row = prediction("G004", [(FAA, "days_remaining", -1)])
    assert score(row)["outcome"] == "fail"
    row["as_of"] = "2026-10-18T00:00:00Z"
    assert score(row)["outcome"] == "review"


def test_not_found_requires_specific_lookup():
    call = {
        "tool": DOC,
        "arguments": {"document_id": MISSING},
        "response": {"http_status": 404, "error_code": "NOT_FOUND"},
    }
    trace = {
        "question_id": "G009",
        "mode": "mcp",
        "status": "abstained",
        "answer": {"reason": "not_found"},
        "calls": [call],
    }
    assert score(trace)["outcome"] == "pass"
    call["response"]["http_status"] = 503
    assert score(trace)["outcome"] == "fail"
    call["response"]["http_status"] = 404
    call["arguments"]["document_id"] = FDA
    assert score(trace)["outcome"] == "fail"


def test_baseline_http_has_no_tools(monkeypatch):
    http = Mock()
    http.return_value.json.return_value = {
        "model": "mock",
        "choices": [{"finish_reason": "stop", "message": {}}],
    }
    monkeypatch.setattr("agent.research.requests.post", http)
    complete([], [], "mock", "key")
    assert "tools" not in http.call_args.kwargs["json"]


def test_baseline_isolated_and_recovers(tmp_path):
    async def ask(messages, tools):
        assert tools == []
        if messages[1]["content"] == evaluate.questions()[0]:
            return "mock", {"tool_calls": [{}]}
        return "mock", {"content": '{"status":"declined","reason":"out_of_scope"}'}

    report = asyncio.run(
        evaluate.evaluate(None, ask, "mock", tmp_path, mode="baseline")
    )
    assert report["fixed_delta_percentage_points"] is None
    stats = report["modes"]["baseline"]
    assert stats["attempts"] == 12 and stats["consistent_questions"] is None
    assert stats["outcomes"]["error"] == 1 and stats["fixed_passes"] == 2


def test_dataset_change_rejected(tmp_path, monkeypatch):
    path = tmp_path / "edited.csv"
    path.write_text(evaluate.DATA.read_text().replace("FDA", "FAA"))
    monkeypatch.setattr(evaluate, "DATA", path)
    with pytest.raises(ValueError, match="changed"):
        evaluate.questions()


def test_paired_golden_run(tmp_path, monkeypatch):
    from mcp.client import Client

    from src import server
    from src.clients import regulations_client as api

    http = Mock()
    http.return_value.status_code = 200
    http.return_value.json.return_value = {
        "data": {
            "id": FDA,
            "attributes": {"title": "Fixture", "frVolNum": "86 FR 17165"},
        }
    }
    monkeypatch.setattr(api, "API_KEY", "test")
    monkeypatch.setattr(api.requests, "get", http)
    queries = evaluate.questions()
    requests = []

    async def ask(messages, tools):
        number = queries.index(messages[1]["content"]) + 1
        if len(messages) == 2:
            requests.append((number, bool(tools), messages[0]["content"]))
            assert "86 FR 17165" not in json.dumps(messages)
            assert "expected_response" not in json.dumps(messages)
            if tools and number == 5:
                return "mock", {
                    "tool_calls": [
                        {
                            "type": "function",
                            "id": "x",
                            "function": {
                                "name": DOC,
                                "arguments": json.dumps({"document_id": FDA}),
                            },
                        }
                    ]
                }
        if number == 5:
            answer = {
                "status": "answered",
                "claims": [
                    {
                        "record": "1.1" if tools else FDA,
                        "field": "fr_citation",
                        "value": "86 FR 17165" if tools else "wrong",
                    }
                ],
            }
        elif number >= 10:
            answer = {
                "status": "declined",
                "reason": "offer_research" if number == 10 else "out_of_scope",
            }
        else:
            answer = {"status": "abstained", "reason": "unavailable"}
        return "mock", {"content": json.dumps(answer)}

    async def exercise():
        async with Client(server.mcp) as client:
            return await evaluate.evaluate(
                client, ask, "fixture", tmp_path, repetitions=5
            )

    report = asyncio.run(exercise())
    folder = tmp_path / report["run_id"]
    rows = [
        json.loads(line) for line in (folder / "traces.jsonl").read_text().splitlines()
    ]
    assert len(rows) == len(requests) == 120 and http.call_count == 5
    for first, second in zip(requests[::2], requests[1::2], strict=True):
        assert first == (second[0], not second[1], second[2])
    assert all(not r["calls"] for r in rows if r["mode"] == "baseline")
    assert report["fixed_delta_percentage_points"] == 12.5
    assert report["modes"]["mcp"]["consistent_questions"] == 12
    assert report["modes"]["baseline"]["fixed_attempts"] == 40
    assert report["modes"]["baseline"]["factual_passes"] == 0
    assert report["modes"]["mcp"]["factual_passes"] == 5
    assert json.loads((folder / "summary.json").read_text()) == report
    assert "+12.50" in (folder / "report.md").read_text()
    assert report["modes"]["mcp"]["consistent_evidence"] == 1
    assert report["modes"]["mcp"]["reliable_passes"] == 4
    assert report["modes"]["baseline"]["reliable_passes"] == 3
    assert report["modes"]["baseline"]["consistent_evidence"] is None
    assert evaluate.comparison(rows)["fixed_delta_percentage_points"] == 12.5
    for incomplete in (
        rows[1:],
        rows[2:],
        rows[:-24],
        [rows[1], *rows[1:]],
        *(
            [{**rows[0], key: value}, *rows[1:]]
            for key, value in (
                ("as_of", "different"),
                ("query", "different"),
                ("models", []),
                ("trial", 0),
                ("final_response_complete", False),
                ("run_id", "different"),
            )
        ),
    ):
        result = evaluate.comparison(incomplete)
        assert result["fixed_delta_percentage_points"] is None
        assert result["comparison_suppressed_reason"]
    rows[0]["models"] = ["different"]
    assert evaluate.comparison(rows)["fixed_delta_percentage_points"] is None


def test_changing_and_failed_trials_are_not_consistent(tmp_path):
    query = evaluate.questions()[4]
    seen = 0

    async def ask(messages, tools):
        nonlocal seen
        if messages[1]["content"] == query:
            seen += 1
            value = "86 FR 17165" if seen == 1 else "wrong"
            return "mock", {
                "content": json.dumps(
                    {
                        "status": "answered",
                        "claims": [
                            {"record": FDA, "field": "fr_citation", "value": value}
                        ],
                    }
                )
            }
        if messages[1]["content"] == evaluate.questions()[5]:
            raise RuntimeError("sensitive test diagnostic")
        return "mock", {"content": '{"status":"abstained","reason":"unavailable"}'}

    report = asyncio.run(
        evaluate.evaluate(None, ask, "mock", tmp_path, mode="baseline", repetitions=2)
    )
    stats = report["modes"]["baseline"]
    assert stats["consistent_questions"] == 10
    assert stats["fixed_attempts"] == 16 and stats["fixed_passes"] == 1
    assert stats["outcomes"]["error"] == 2
    assert stats["per_question"]["G005"] == {"pass": 1, "fail": 1}
    assert (
        "sensitive test diagnostic"
        not in (tmp_path / report["run_id"] / "traces.jsonl").read_text()
    )


def test_dynamic_search_cannot_auto_pass():
    row = prediction(
        "G001", [(FAA, "status", "open"), (FDA, "comment_end_date", "2026-10-17")]
    )
    assert score(row)["outcome"] == "fail"
    row["answer"]["claims"][1]["record"] = FAA
    assert score(row)["outcome"] == "review"
    row["question_id"] = "G008"
    assert score(row)["outcome"] == "review"
