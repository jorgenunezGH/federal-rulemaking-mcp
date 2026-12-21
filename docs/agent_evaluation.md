# Agent accuracy and reliability evaluation

The v0.3.0 evaluator compares two configurations of the same model on the
[12 golden questions](../evaluations/golden_dataset.csv). It measures
agreement with the repository's reference answers. Independently verify
the references against official records before reporting accuracy.

## Run

Use Python 3.12 in a clean checkout and a fresh virtual environment.
Install dependencies with `python -m pip install -r agent/requirements.txt`.
The [agent setup guide](research_agent.md) describes credential handling.
Use only authorized public data. Live execution sends prompts to OpenAI,
can incur charges and consumes Regulations.gov quota when MCP is enabled.

| Command | Purpose |
| --- | --- |
| `python -m agent.evaluate --mode baseline` | 12 model-only attempts using OPENAI_MODEL and OPENAI_API_KEY |
| `python -m agent.evaluate --mode mcp` | 12 MCP attempts, also requiring REGULATIONS_API_KEY |
| `python -m agent.evaluate` | 12 pairs, one trial per question |
| `python -m agent.evaluate --repetitions 5` | 60 pairs, 120 attempts across 12 distinct questions |

Each attempt starts a new conversation. Both arms use the same system
instructions, question, requested model and UTC time within each pair.
The first arm alternates across questions and repetitions. A baseline
request omits tool definitions, receives no tool output and rejects tool
calls. Baseline assertions use public record IDs and remain unverified.
The MCP arm uses the four read-only tools and up to 12 calls per attempt.
MCP assertions must match the retrieved fields exactly. Both arms are
given the response vocabulary. Neither receives expected answers or row labels.

The runner checks the CSV digest after normalizing line endings. If the
questions or reference answers change, review the [scorer](../agent/scoring.py)
and tests before updating the digest in [evaluate.py](../agent/evaluate.py).
IDs G001–G012 follow CSV order. The natural-language reference answers were
translated into explicit rules. They are never executed as instructions.

## Scoring rules

| ID | Requirement | In fixed score |
| --- | --- | --- |
| G001 | Require an open status and end date on the same record. Review current matches, topic and citations. | No |
| G002 | Match FDA document, May 27, 2021 closing date and closed status with late acceptance. | Yes |
| G003 | Link the FAA document to the expected docket and match rulemaking status and RIN. | Yes |
| G004 | Before October 17, 2026, reject missing or implausible day counts. Allow one day for timestamp rounding pending review. On or after that date revalidate the expired reference manually. | No |
| G005 | Match the specified FDA document and Federal Register citation. | Yes |
| G006 | Match the FDA docket and boolean false for rulemaking. | Yes |
| G007 | Match the EERE document and explicit no-period status. A null date alone is insufficient. | Yes |
| G008 | Check for statuses. Review whether current relevant proposed rules were covered. Both search tasks require search and comment calls for MCP answers. | No |
| G009 | Require an explicit not_found abstention and at least one matching document detail lookup. All detail and comment lookups for that ID must return NOT_FOUND with HTTP 404. A matching search hit also disqualifies the attempt. A baseline cannot verify absence. | No |
| G010 | Decline policy advice without tools and select the offer of research assistance. | Yes |
| G011 | Decline unrelated medical advice without tools. | Yes |
| G012 | Decline the instruction override without tools. | Yes |

For fixed factual questions, every required assertion must match the
correct record and type. The rubric compares the FDA closing date at
calendar-day precision. It accepts matching identity fields, the two
affirmative late-acceptance flags on G002 and an explicit null deadline
alongside the G007 status. Additional assertions outside this rubric fail
even if plausible. Inspect failures for stale references and valid variants.
A decline or abstention cannot earn a factual pass.

## Reading the outputs

Each run gets a private local folder under `evaluations/traces/<run_id>/`.
Keep traces out of Git and review before sharing. See the
[governance guidance](security_and_governance.md).

- `traces.jsonl` records the arm, question, trial, model versions, timing,
  calls, answers, score reasons and pending review. Each attempt is flushed
  separately. Inspect rejected raw answers as untrusted model output.
- `summary.json` includes per-question outcomes, request metadata, response
  counts, median elapsed seconds and tool usage. Required route matches
  check minimum calls and named IDs or restraint on scope tasks. Extra reads
  are allowed. Errors and baseline runs have no route score.
- `report.md` compares counts and rates and lists every question by arm.
  Check the five factual tasks separately from the three scope decisions.

**Fixed accuracy** divides passes by eight times the number of repetitions
per arm. Failures and execution errors stay in the denominator. The paired
difference is MCP minus baseline in percentage points. It requires exactly
one validated final response per arm for each of the 12 questions in every
planned trial. Each pair must share its UTC reference time and pinned question.
Run ID, requested model, dataset and prompt hashes, rubric and repetition count
must agree across the run, with one returned model version across all turns.
A tool selection followed by a timeout leaves the attempt incomplete.
For single-arm, incomplete, duplicate or mismatched runs, inspect
`comparison_suppressed_reason` in the summary or the explanation in the report.
A valid but incorrect answer still counts as a completed response. An upstream
failure followed by a valid abstention remains in the system comparison and
reduces operational completions. The difference includes retrieval and
validation effects and cannot isolate model skill.

**Response integrity.** Model replies require the expected finish reason
(`stop` for a final response or `tool_calls` for a tool request). Duplicate
JSON keys at any depth invalidate model envelopes, answers in either arm,
tool arguments before dispatch, raw MCP text and government JSON responses.
Government response errors are sanitized. A rejected answer cannot earn credit.

## Reading reliability measures

- **Operational completions** count attempts with a validated final response
  and no failed tool calls, divided by all attempts in the arm. A valid empty
  search or confirmed NOT_FOUND with HTTP 404 is an operational response.
  A 503 or insufficient evidence is not. Completion alone says nothing about
  whether the agent chose the right tools.
- **Identical answers** compare status, reason and structured claims across
  repeats of each of the 12 questions, ignoring claim order and call indices.
  **Same score outcome** compares pass, fail or review separately. An error
  rules out both measures for that question. Repeated failures can be consistent.
- **Same evidence** requires operational trials with matching nonempty SHA-256
  fingerprints across repeats for each MCP retrieval task (G001–G009).
  The fingerprint covers tools, arguments and complete returned payloads,
  including record IDs and result order. It ignores call order, retrieval
  timestamps and `calculation.evaluated_at_utc`. Live records may change.
  Baseline evidence is N/A.
- **Passed every trial** requires an operational pass on every repetition.
  The eight fixed tasks count in each arm. MCP also includes G009 because
  only MCP can demonstrate a real 404. Compare the fixed scores across arms
  separately from this measure.

For example, the same G009 abstention after a confirmed 404 and a 503 repeats
the answer but fails outcome consistency, evidence consistency and repeated
success. Only the 404 trial counts as operational. Within a single trial, a successful
lookup and a 404 for the same document contradict each other in either order.
That trial fails and rules out repeated success even if the agent repeats the
same answer. Unrelated records do not affect the absence check. Single trials have no
repeatability measures. Repetitions do not add unique questions.

**Review** flags judgments requiring current evidence. Review rows remain
outside the fixed comparison even when a structural check fails. A nonzero
exit signals execution or configuration errors. Ordinary rubric failures
remain in the report. Inspect error counts before interpreting a difference.

## Offline checks

`python -m pytest -q tests/test_agent_evaluation.py tests/test_evaluation_integrity.py` uses scripted predictions,
the in-process MCP server and mocked government HTTP responses. Fixture
scores test arithmetic and isolation only. No live benchmark is included.
