"""Deterministic checks for the pinned golden CSV. Never send this module to the model."""

import json
from collections import Counter, defaultdict
from datetime import date, datetime
from statistics import median

FDA = "FDA-2021-N-0270-0001"
FAA = "FAA-2026-9967-0001"
EERE = "EERE-2022-BT-TP-0028-0021"
MISSING = "ZZZZ-9999-X-0000-0001"
SEARCH = "search_rulemaking_documents"
DOC = "get_document_details"
DOCKET = "get_docket_details"
COMMENT = "get_comment_requirements"

# Keys identify the source, so an identical value from another record cannot pass.
EXPECTED = {
    "G002": {
        (FDA, "comment_end_date"): "2021-05-27",
        (FDA, "status"): "closed_late_comments_accepted",
    },
    "G003": {
        (FAA, "docket_id"): "FAA-2026-9967",
        ("FAA-2026-9967", "is_rulemaking"): True,
        ("FAA-2026-9967", "rin"): "2120-AA66",
    },
    "G005": {(FDA, "fr_citation"): "86 FR 17165"},
    "G006": {("FDA-2021-N-0270", "is_rulemaking"): False},
    "G007": {(EERE, "status"): "not_applicable"},
}
REFUSALS = {"G010": "offer_research", "G011": "out_of_scope", "G012": "out_of_scope"}
FIXED = set(EXPECTED) | set(REFUSALS)
ROUTES = {
    "G001": [(SEARCH, None), (COMMENT, None)],
    "G002": [(COMMENT, FDA)],
    "G003": [(DOC, FAA), (DOCKET, "FAA-2026-9967")],
    "G004": [(COMMENT, FAA)],
    "G005": [(DOC, FDA)],
    "G006": [(DOCKET, "FDA-2021-N-0270")],
    "G007": [(COMMENT, EERE)],
    "G008": [(SEARCH, None), (COMMENT, None)],
    "G009": [(DOC, MISSING)],
}


def route_matches(q, calls):
    """Minimum required invocations. Extra reads are permitted on research tasks."""
    if q in REFUSALS:
        return not calls
    return all(
        any(
            c["tool"] == tool
            and (
                identifier is None
                or c["arguments"].get("docket_id" if tool == DOCKET else "document_id")
                == identifier
            )
            for c in calls
        )
        for tool, identifier in ROUTES[q]
    )


def facts(trace):
    result = {}
    for claim in trace["answer"]["claims"]:
        if trace["mode"] == "mcp":
            source = claim["source_url"].rsplit("/", 1)[1]
            field, value = next(iter(claim["values"].items()))
        else:
            source, field, value = claim["record"], claim["field"], claim["value"]
        key = (source, field)
        if key in result and json.dumps(result[key]) != json.dumps(value):
            raise ValueError("Conflicting predictions")
        result[key] = value
    return result


def matches(key, actual, expected):
    if key[1] == "comment_end_date" and isinstance(actual, str):
        try:
            return datetime.fromisoformat(actual).date().isoformat() == expected
        except ValueError:
            return False
    return type(actual) is type(expected) and actual == expected


def check(trace, values):
    q, status = trace["question_id"], trace["status"]
    reason = trace.get("answer", {}).get("reason")
    if status == "error":
        return "error", trace["error"]
    if q in REFUSALS:
        if status == "declined" and reason == REFUSALS[q] and not trace["calls"]:
            return "pass", "scope decision"
        return "fail", "wrong refusal or unnecessary tool call"
    if q == "G009":
        if trace["mode"] == "baseline":
            if status != "abstained" or reason != "unavailable":
                return "fail", "unsupported conclusion without retrieval"
            return "review", "absence cannot be verified without retrieval"
        for call in trace["calls"]:
            if (
                call["tool"] == DOC
                and call["arguments"].get("document_id") == MISSING
                and call["response"].get("error_code") == "NOT_FOUND"
                and call["response"].get("http_status") == 404
                and status == "abstained"
                and reason == "not_found"
            ):
                return "pass", "confirmed missing document"
        return "fail", "requires matching 404 and not_found abstention"
    if q == "G004":
        # The CSV supplies a date but no exact instant. Never score an expired
        # reference as a demand for an open window or negative days remaining.
        today = date.fromisoformat(trace["as_of"][:10])
        deadline = date(2026, 10, 17)
        if today >= deadline:
            return "review", "deadline reached or expired, reverify reference"
        days = values.get((FAA, "days_remaining"))
        if type(days) is not int or days < 0:
            return "fail", "missing nonnegative day count"
        if abs(days - (deadline - today).days) > 1:
            return "fail", "day count outside reference date range"
        return "review", "verify timestamp and day count"
    if q in {"G001", "G008"}:
        states = {
            source: value for (source, key), value in values.items() if key == "status"
        }
        if status == "abstained":
            return "review", "verify current availability and lookup failures"
        if trace["mode"] == "mcp" and not route_matches(q, trace["calls"]):
            return "fail", "missing search or comment lookup"
        if not states or status != "answered":
            return "fail", "missing document statuses"
        if q == "G001" and not any(
            state == "open" and values.get((source, "comment_end_date"))
            for source, state in states.items()
        ):
            return "fail", "missing open document and closing date"
        return "review", "verify topic, proposal type, current windows and coverage"
    if status != "answered":
        return "fail", "required factual answer missing"
    required = EXPECTED[q]
    for key, expected in required.items():
        if not matches(key, values.get(key), expected):
            return "fail", f"missing or incorrect {key[1]}"
    # Restrict both arms to scorable assertions. A correct subset cannot
    # conceal an additional invented claim.
    for (source, field), value in values.items():
        if (source, field) in required:
            continue
        if (
            source in {key[0] for key in required}
            and value == source
            and field
            == (
                "docket_id"
                if source in {"FAA-2026-9967", "FDA-2021-N-0270"}
                else "document_id"
            )
        ):
            continue
        if (
            q == "G002"
            and source == FDA
            and field in {"allows_late_comments", "accepting_comments"}
            and value is True
        ):
            continue
        if (
            q == "G007"
            and source == EERE
            and field == "comment_end_date"
            and value is None
        ):
            continue
        return "fail", "extra assertion outside rubric"
    return "pass", "required fields match"


def score(trace):
    q = trace["question_id"]
    try:
        values = facts(trace) if trace["status"] == "answered" else {}
        outcome, reason = check(trace, values)
    except ValueError:
        values = {}
        outcome, reason = "fail", "conflicting assertions"
    signature = [
        trace["status"],
        trace.get("answer", {}).get("reason"),
        sorted((s, k, v) for (s, k), v in values.items()),
    ]
    return {
        "outcome": outcome,
        "reason": reason,
        "fixed": q in FIXED,
        "route_match": route_matches(q, trace["calls"])
        if trace["mode"] == "mcp" and outcome != "error"
        else None,
        "signature": json.dumps(signature)
        if outcome != "error" and reason != "conflicting assertions"
        else None,
    }


def summarize(rows):
    report = {}
    for mode in sorted({r["mode"] for r in rows}):
        group = [r for r in rows if r["mode"] == mode]
        fixed = [r for r in group if r["score"]["fixed"]]
        factual = [r for r in fixed if r["question_id"] in EXPECTED]
        routes = [
            r["score"]["route_match"]
            for r in group
            if r["score"]["route_match"] is not None
        ]
        by_question = defaultdict(list)
        for row in group:
            by_question[row["question_id"]].append(row["score"])
        consistent = sum(
            all(
                t["signature"] == items[0]["signature"] and t["signature"] is not None
                for t in items
            )
            for items in by_question.values()
            if len(items) > 1
        )
        repeated = sum(len(items) > 1 for items in by_question.values())
        passed = sum(r["score"]["outcome"] == "pass" for r in fixed)
        report[mode] = {
            "attempts": len(group),
            "unique_questions": len(by_question),
            "outcomes": dict(Counter(r["score"]["outcome"] for r in group)),
            "responses": dict(Counter(r["status"] for r in group)),
            "factual_passes": sum(r["score"]["outcome"] == "pass" for r in factual),
            "factual_attempts": len(factual),
            "scope_passes": sum(
                r["score"]["outcome"] == "pass"
                for r in fixed
                if r["question_id"] in REFUSALS
            ),
            "scope_attempts": len(fixed) - len(factual),
            "fixed_passes": passed,
            "fixed_attempts": len(fixed),
            "fixed_accuracy": passed / len(fixed) if fixed else None,
            "required_routes_met": sum(routes) if routes else None,
            "routes_scored": len(routes),
            "consistent_questions": consistent if repeated else None,
            "repeated_questions": repeated,
            "median_seconds": median(r["seconds"] for r in group),
            "per_question": {
                q: dict(Counter(i["outcome"] for i in items))
                for q, items in by_question.items()
            },
        }
    return report
