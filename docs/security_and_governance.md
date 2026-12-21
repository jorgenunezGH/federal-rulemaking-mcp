# Security & Governance — Federal Rulemaking Read MCP Server

**Track:** Service "Read" Integration
**Author:** Jorge Nunez
**Scope:** Read-only server and optional research agent

---

## Governance Principle

MCP exposes **capabilities and context**. It does not, and should not,
determine who holds organizational authority. Authorization decisions
remain with the calling system and the human operator.

This server is deliberately **read-only**. It cannot change state in any
government system.

---

## Server boundaries

| Boundary | Implementation | Status |
| --- | --- | --- |
| No write operations | Only HTTP GET requests are issued | Implemented |
| No authority inference | Server never evaluates user role or permission | Implemented |
| Fail-closed | Missing API key or failed validation returns an error, never a partial or guessed result | Implemented |
| Bounded surface | Four tools, each with an explicit typed contract | Implemented, 4 of 4 |
| Provenance required | Every result carries a `source_url` to the authoritative record | Implemented |
| Uncertainty stated | Unresolvable data returns an explicit "could not be determined" | Implemented |

---

## Server secrets

- API key is read from an environment variable via `.env`
- `.env` is excluded by `.gitignore` and never committed
- `.env.example` provides a placeholder-only template
- The API key is never written to logs, responses, or error messages
- The client discards upstream error bodies and disables redirects

Verified by scanning all tracked Python, Markdown, JSON, CSV, text, and
INI files for assigned key values. No exposed credentials found.

---

## Server data handling

| Consideration | Position |
| --- | --- |
| Data classification | Public — Regulations.gov is a public federal portal |
| PII | None retrieved; the server requests document and docket metadata only |
| Persistence | None — no caching or storage beyond the request |
| Logging | No secrets, no request bodies, no user identifiers |

---

## Input Validation

All tool inputs are validated by Pydantic models **before** any outbound
API call.

| Rule | Purpose | Status |
| --- | --- | --- |
| `search_term` min length 1 | Prevents empty or wildcard queries | Implemented, test passing |
| `page_size` between 5 and 250 | Enforces the upstream API's documented limits | Implemented, tests passing |
| Document ID pattern, 3+ segments | Rejects malformed identifiers before a network call | Implemented, tests passing |
| Docket ID pattern, 2+ segments | Dockets have one fewer segment than their documents | Implemented, tests passing |

Validation failures return structured errors and consume zero rate limit.
Covered by scenarios S04 and S07.

---

## Failure Behavior

HTTP 200 alone does not establish provenance. The client validates the
response envelope, each identifier and the attributes before the server
constructs a citation. Failed validation returns `INVALID_UPSTREAM_RECORD`.
Incomplete evidence for comment eligibility returns `INSUFFICIENT_EVIDENCE`.
Neither response enters the agent's citation index. Missing dates cannot
establish that a comment period never existed. See the
[tool contracts](tool_contracts.md) and `tests/test_upstream_records.py`.


| Condition | Behavior | Status | Verified by |
| --- | --- | --- | --- |
| Missing API key | Fail closed with a clear configuration error | Implemented | Manual |
| Invalid input | Reject before any network call | Implemented | S04, S07, S12 tests |
| Upstream 404 | `DocumentNotFoundError` caught; clear "not found" message | Implemented | S06, S09, S12b |
| Upstream 403 | Client error raised, not empty results | Implemented | S12e, mocked |
| Upstream 429 (rate limit) | Graceful error with retry guidance | Implemented | S12, mocked |
| Upstream 500 | Status code reported; body discarded | Implemented | S12c, mocked |
| Upstream timeout | 10-second timeout on every request | Implemented | S12d |
| Contradictory upstream data | Explicit uncertainty rather than an inferred answer | Implemented | S11 tests |

No condition produces a stack trace to the caller.

For upstream failures, MCP returns a controlled message, error code and
HTTP status when available. Search failures have an error code even when
the result list is empty. A successful search with no matches has none.
Do not treat a service failure as evidence that a record does not exist.
The offline test `test_error_boundary_and_replay` checks all four tools for
diagnostic leakage into the model conversation and saved traces.

---

## Design Decision: Flag Precedence Over Date Arithmetic

The Regulations.gov API exposes both a `withinCommentPeriod` boolean and
explicit `commentStartDate` and `commentEndDate` fields. These can
disagree.

Withdrawal takes priority. Otherwise, when `withinCommentPeriod=true`
and `openForComment=false`, the tool returns `INSUFFICIENT_EVIDENCE`
without a submission link or eligibility assertion. The reverse combination
can support late submissions when the deadline has passed and
`allowLateComments=true`.

**Rule applied:** `withinCommentPeriod` takes precedence over locally
computed date comparisons.

**Rationale:** The agency owns the authoritative answer to whether it is
accepting comments. A published end date may lag an extension. Trusting
local arithmetic over the agency's own flag risks telling an analyst a
window is closed when it is not — the more consequential of the two
possible errors.

**Consequence:** When the flag reports open but the end date has passed,
`days_remaining` would compute negative. It is clamped to zero and paired
with the message "closing today or already past the published end date,"
so the output stays honest without implying a deadline that has lapsed.

**Covered by:** `test_within_period_flag_overrides_stale_end_date`

---

## Design Decision: Conditional Submission Link

`get_comment_requirements` returns `comment_url` only when
`accepting_comments` is true. On a closed window it is suppressed to null.

**Rationale:** Offering a submission link for a closed comment period
invites a wasted action. Withholding it is a small safeguard against an
analyst acting on a deadline that has passed.

**Note on the boundary case:** A document with status
`closed_late_comments_accepted` reports `accepting_comments: true` and
therefore does receive a link. Late comments genuinely are accepted, so
suppressing it would prevent a legitimate action. The status enum name and
the summary text both state plainly that submissions fall outside the
official window.

---

## Deferred: Write Path Controls

If a write integration is added later, the following controls are required
**before** any submission capability is enabled:

- A verified approval artifact must accompany every write request
- Idempotency keys to prevent duplicate submissions
- Correlation IDs linking prepare, approve, submit, and receipt
- An auditable receipt returned for every accepted submission
- Fail-closed behavior if approval or monitoring is unavailable

**Current status:** Not implemented. Pending confirmation of a safe
non-production submission environment.

**No API submissions were performed at any point during this project.**

---

## Environment Constraint

Local MCP runtime startup is currently blocked on the development
workstation. The MCP SDK import chain fails when loading a compiled
Windows extension:

```text
ImportError: DLL load failed while importing win32job:
Access is denied.
```

An earlier, similar restriction affecting the `cryptography` package
stopped reproducing later in the same session without configuration
changes, suggesting endpoint-protection scan locks on newly written
compiled binaries.

The analytical logic, API client, data models, and input validation are
decoupled from the MCP SDK and verified working independently. All 30
tests run without importing the transport layer.

See `environment_constraints.md` for full diagnostics.

---

## Read Flow

| Step | Actor | Action | Returns |
| --- | --- | --- | --- |
| 1 | Analyst | Asks about proposed rules on a topic | — |
| 2 | Agent | Calls `search_rulemaking_documents` | Document list, each with `source_url` |
| 3 | Agent | Calls `get_document_details` | Full metadata plus parent `docket_id` |
| 4 | Agent | Calls `get_docket_details` | Docket context plus derived `is_rulemaking` |
| 5 | Agent | Calls `get_comment_requirements` | Resolved status, summary, conditional `comment_url` |
| 6 | Analyst | Receives cited summary | Draft evidence for human review |

The server uses GET for Regulations.gov. The optional agent sends POST
requests to the model provider. Comment status resolution runs in `src/comment_status.py` with no
network or MCP dependency, which is why it can be tested on a workstation
where the transport layer cannot start.

### Error paths

| Condition | Behavior |
| --- | --- |
| Input fails Pydantic validation | Structured error before any network call |
| Upstream 404 | `DocumentNotFoundError`; clear "not found" message |
| Upstream 403 | Client error raised, not empty results |
| Upstream 429 | Graceful error with retry guidance |
| Upstream 500 | Status reported, response body discarded |
| Upstream timeout | 10-second limit on every request |
| Contradictory comment flags | Explicit "could not be determined" status |

No condition produces a stack trace to the caller.

## Attack Surface

| # | Surface | Risk | Mitigation |
| --- | --- | --- | --- |
| 1 | MCP protocol endpoint | Malformed or hostile tool input causing errors or unintended requests | Pydantic validation on every input; ID format patterns; `page_size` bounded 5–250; validation precedes any network call |
| 2 | Outbound HTTP requests | Server abused to reach unintended endpoints | Base URL hardcoded in `regulations_client.py`; no user-supplied URLs; path segments come only from validated ID patterns |
| 3 | API key handling | Credential leaked through logs or error messages | Key read from environment, never logged; rate limit errors use a fixed string; upstream error bodies discarded; verified by `test_rate_limit_error_does_not_leak_response_body` |
| 4 | Upstream response content | Malicious or malformed API response propagating to the agent | Responses parsed into Pydantic output models; absent fields normalized; unresolvable comment flags return explicit uncertainty rather than an inferred value |
| 5 | Resource exhaustion | Unresponsive upstream hanging the agent | 10-second timeout on every request, verified by `test_client_timeout_is_configured` |

### Outside the server boundary

| Surface | Why |
| --- | --- |
| Write operations | Only HTTP GET is issued; no POST, PUT, PATCH, or DELETE |
| Data confidentiality | All retrieved data is published federal rulemaking information |
| Persistence | No caching or storage beyond the request |
| User data | No user identifiers collected, logged, or transmitted |

### Server assumptions

This security model assumes:

- The server is used to access Regulations.gov data only, as designed
- Users trust Regulations.gov as the authoritative source
- Network egress to `api.regulations.gov` is permitted in the deployment environment
- The MCP client enforces whatever authorization the calling organization requires — this server does not determine who holds authority


## Optional agent and human oversight

Run only in an authorized environment with public research questions and
records. The agent sends prompts, tool schemas, questions and retrieved
evidence to OpenAI Chat Completions over HTTPS. It requests `store: false`.
Confirm provider retention and organizational requirements before use.
Keep both API keys outside version control. Only the model API receives
the model key. Government requests use the Regulations.gov key.

The agent permits the four read tools and at most 12 invocations per
question. Treat retrieved strings and model responses as untrusted data.
The prompt alone cannot guarantee resistance to instruction injection.
Review output as data and never execute embedded instructions.

### Evidence checks

An answered claim must reproduce one scalar from a returned record with
the same JSON type and value. The renderer uses the source value directly.
A null supports only a report of the null field. Missing fields, conflicting
values and extra model prose invalidate the answer. Check relevance, source
completeness, freshness and interpretation manually before relying on it.
A field match alone cannot establish that the agent answered the question.

For comment status, use the trace's code revision and the response's
`calculation` object to replay the resolver. The snapshot preserves the
exact UTC reference time, rule version and supplied inputs, including the
government window flag. Absent inputs stay absent. Review conflicting
dates and flags against the official record before acting on a deadline.

### Local trace lifecycle

Each run writes JSONL under `evaluations/traces/`, excluded from Git.
The directory is requested with owner-only access when created. Verify
permissions on shared machines and existing directories. Traces contain
questions, arguments, tool results and raw model output, even for some
rejected answers. Configured API key redaction cannot remove all sensitive
content. Restrict access, inspect and sanitize any excerpts before sharing,
and dispose of traces according to applicable retention requirements.
These files are editable and provide no tamper protection.

All reviews begin pending. The analyst should independently verify claims
against official records and document corrections and disposition before
use. The runner does not approve findings or authorize government action.
