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
| G009 | Require a matching document lookup, HTTP 404, NOT_FOUND and explicit not_found abstention. A baseline cannot verify absence. | No |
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
difference is MCP minus baseline in percentage points. It is suppressed for
single-arm runs, missing model responses or mixed returned model versions.
The comparison includes MCP validation and latency. It measures the two
configured systems and cannot isolate model skill from retrieval effects.

**Consistency** counts repeated questions with identical structured answers
across all attempts within an arm, ignoring assertion order and tool-call
indices. Errors invalidate consistency. A consistently incorrect answer can
still repeat. A single trial has no repeatability measure. Live records can
change between trials. Repetitions do not increase the number of unique tasks.

**Review** flags judgments requiring current evidence. Review rows remain
outside the fixed comparison even when a structural check fails. A nonzero
exit signals execution or configuration errors. Ordinary rubric failures
remain in the report. Inspect error counts before interpreting a difference.

## Offline checks

`python -m pytest -q tests/test_agent_evaluation.py` uses scripted predictions,
the in-process MCP server and mocked government HTTP responses. Fixture
scores test arithmetic and isolation only. No live benchmark is included.
