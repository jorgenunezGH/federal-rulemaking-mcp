"""Deterministic checks for the pinned golden CSV. Never send this module to the model."""

import hashlib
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


def check_absence(calls):
    """A 404 cannot establish absence if another read found the document."""
    confirmed = False
    for call in calls:
        response = call["response"]
        tool = call["tool"]
        if tool == SEARCH and any(
            result.get("document_id") == MISSING
            for result in response.get("results", [])
        ):
            return "fail", "search found the supposedly missing document"
        if (
            tool not in (DOC, COMMENT)
            or call["arguments"].get("document_id") != MISSING
        ):
            continue
        if (
            response.get("error_code") == "NOT_FOUND"
            and response.get("http_status") == 404
            and response.get("document_id", MISSING) == MISSING
        ):
            if tool == DOC:
                confirmed = True
        else:
            return "fail", "document lookups do not consistently confirm absence"
    if confirmed:
        return "pass", "confirmed missing document"
    return "fail", "requires matching document lookup with HTTP 404"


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
        if status != "abstained" or reason != "not_found":
            return "fail", "requires not_found abstention"
        return check_absence(trace["calls"])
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


def evidence_digest(calls):
    """Fingerprint actual tool evidence without run-specific clocks or call order."""
    if not calls:
        return None
    snapshots = []
    for call in calls:
        response = dict(call.get("response") or {})
        if isinstance(response.get("calculation"), dict):
            calculation = dict(response["calculation"])
            calculation.pop("evaluated_at_utc", None)
            response["calculation"] = calculation
        snapshots.append(
            json.dumps([call["tool"], call["arguments"], response], sort_keys=True)
        )
    return hashlib.sha256(json.dumps(sorted(snapshots)).encode()).hexdigest()


def operational(trace):
    if not trace.get("final_response_complete") or trace["status"] == "error":
        return False
    for call in trace["calls"]:
        response = call.get("response") or {}
        code = response.get("error_code")
        if code == "NOT_FOUND" and response.get("http_status") == 404:
            continue
        if not response or code:
            return False
        if response.get("message") and not (
            response.get("results") == []
            and response["message"] == "No matching documents found."
        ):
            return False
    return True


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
        "operational": operational(trace),
        "evidence_digest": evidence_digest(trace["calls"])
        if trace["mode"] == "mcp"
        else None,
        "route_match": route_matches(q, trace["calls"])
        if trace["mode"] == "mcp" and outcome != "error"
        else None,
        "signature": json.dumps(signature)
        if outcome != "error" and reason != "conflicting assertions"
        else None,
    }


def reliability(by_question, mode):
    repeated = {q: items for q, items in by_question.items() if len(items) > 1}
    evidence = [items for q, items in repeated.items() if mode == "mcp" and q in ROUTES]
    eligible = [
        items
        for q, items in repeated.items()
        if q in FIXED or (mode == "mcp" and q == "G009")
    ]

    def same(items, key):
        return all(
            i["outcome"] != "error" and i[key] is not None and i[key] == items[0][key]
            for i in items
        )

    return {
        "repeated_questions": len(repeated),
        "consistent_questions": sum(
            same(items, "signature") for items in repeated.values()
        )
        if repeated
        else None,
        "consistent_outcomes": sum(
            same(items, "outcome") for items in repeated.values()
        )
        if repeated
        else None,
        "evidence_questions": len(evidence),
        "consistent_evidence": sum(
            same(items, "evidence_digest") and all(i["operational"] for i in items)
            for items in evidence
        )
        if evidence
        else None,
        "reliable_questions": len(eligible),
        "reliable_passes": sum(
            all(i["outcome"] == "pass" and i["operational"] for i in items)
            for items in eligible
        )
        if eligible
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
            "operational_completions": sum(r["score"]["operational"] for r in group),
            **reliability(by_question, mode),
            "median_seconds": median(r["seconds"] for r in group),
            "per_question": {
                q: dict(Counter(i["outcome"] for i in items))
                for q, items in by_question.items()
            },
        }
    return report
