# Changelog

## Unreleased — v0.3.0 agent accuracy and reliability evaluation

- Compare MCP and model-only answers on the same 12 questions with repeated trials.
- Score five factual tasks and three scope decisions. Report time-dependent,
  search and missing-record tasks separately.
- Save per-attempt evidence, error counts, repeatability and an accuracy
  comparison locally. See the [evaluation guide](docs/agent_evaluation.md).

## [v0.2.0] — Post-hackathon research agent

Jorge Nunez continued development after the GSA × IBM MCP Hackathon.
[PR #1](https://github.com/jorgenunezGH/federal-rulemaking-mcp/pull/1)
introduced the following changes in response to feedback about documenting
and evaluating agent performance.

### Added

- A read-only agent runs the existing 12 questions in separate conversations.
  The model sees each question without its reference answer.
- Local traces link each structured claim to the retrieved record, source
  URL, field and value. Comment calculations include the inputs, UTC
  reference time and rule version for replay.
- Offline regression tests cover claim validation, upstream failures,
  mismatched records, conflicting eligibility flags and late comments.

### Changed

- Invalid government records cannot supply citations. The client discards
  upstream error bodies before messages reach the agent.
- Conflicting eligibility flags return insufficient evidence and suppress
  the submission link. Verified late acceptance remains distinct from an
  open formal comment period.
- The historical results leave 17 previously scored tool-selection cells
  and the missing S10 latency blank. The 22 functional outcomes are unchanged.

### Verification and limits

139 offline tests passed. The tests use scripted model replies and simulated
API responses. Live agent accuracy remains unmeasured. Analysts must still
check whether the evidence answers the question completely and accurately.

[Run the agent](docs/research_agent.md) · [Compare both versions](https://github.com/jorgenunezGH/federal-rulemaking-mcp/compare/v0.1.0-hackathon...v0.2.0)

## [v0.1.0-hackathon] — Team 003 submission

The historical tag preserves Team 003’s submitted Git revision
[19f979b](https://github.com/jorgenunezGH/federal-rulemaking-mcp/commit/19f979bcd1496b7d62bebcb1dce6484e6768feb8),
committed September 15, 2026. It includes four read-only Regulations.gov
tools, comment-period logic, evaluation scenarios and the original
documentation. The tag covers tracked files only. It does not establish
the exact contents of a deployed container.

[v0.2.0]: https://github.com/jorgenunezGH/federal-rulemaking-mcp/releases/tag/v0.2.0
[v0.1.0-hackathon]: https://github.com/jorgenunezGH/federal-rulemaking-mcp/tree/v0.1.0-hackathon
