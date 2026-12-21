# Run the 12-question research agent

Use Python 3.12 in a fresh virtual environment with MCP SDK 2 support.
From the repository root, run these commands after activating the environment.

```sh
python -m pip install -r agent/requirements.txt
python -m pytest -q tests/test_research_agent.py
```

The integration tests use the actual in-process MCP server, synthetic records
and scripted model replies. They require no credentials. Verify that the
protocol tests ran if using a different SDK. Legacy HTTP mock tests in the
full suite also need a nonempty REGULATIONS_API_KEY such as offline-placeholder.

## Live execution

Use only an authorized environment and public data. The runner sends the
questions, tool definitions and returned evidence to OpenAI Chat Completions
and makes read-only requests to Regulations.gov. Usage may incur charges.
Set OPENAI_MODEL to a model supporting function calling and JSON object mode.
Set OPENAI_API_KEY and REGULATIONS_API_KEY in your environment or a local
.env file following [.env.example](../.env.example). Keep credentials private.

```sh
python -m agent.run
```

The command starts the repository server in memory. No HTTP listener is
needed. Each [dataset](../evaluations/golden_dataset.csv) question starts
a fresh conversation. Reference answers, task labels and tool expectations
stay out of the model input. The model can choose among four read-only tools
and make up to 12 calls per question. It can abstain on missing evidence
or decline requests outside federal rulemaking.

## Review the evidence

The command prints a unique evaluations/traces/*.jsonl path. Each line is
flushed after one question. G001 through G012 follow CSV order. Use the
dataset digest to identify the exact version. Each trace records the Git
revision when available, prompt digest, requested and returned model names,
UTC times, tool arguments and responses, and the final model output when
available. Use a clean checkout for reproducibility. Keep traces local and
inspect them for sensitive content before sharing. The runner redacts the
configured API keys and omits exception bodies.

For example, a claim referencing record 2.1 and field comment_end_date
points to the first record returned by the second tool call. Compare the
claim text with the recorded field value, open its Regulations.gov source
URL and check for later changes. For dates, use the exact calculation time in the tool response. Review late-comment eligibility separately from formal deadlines.

The model returns one assertion per field, such as
`{"record":"2.1","field":"status","value":"closed"}`. The renderer builds
the displayed claim from the matching source field. Older free-text claims
are rejected. Treat `raw_answer` as unverified model output.

* **answered** requires exact scalar matches, including types. A
  `field_match` can still be irrelevant. A `reported_null` means the tool
  returned null and cannot establish that a deadline does not exist.
* **declined** uses `out_of_scope`. **abstained** uses `unavailable`.
  Inspect the tool calls for failures and inappropriate retrieval.
* **error** includes unsupported values, invalid references and execution
  failures. `ContradictedClaim` signals disagreement with the record and
  `InsufficientEvidence` flags an assertion based on a null. The runner
  continues and exits nonzero if any question failed.

To replay comment calculations at the recorded code revision, use
`calc = call["response"]["calculation"]` and call
`resolve_comment_status(calc["inputs"], datetime.fromisoformat(calc["evaluated_at_utc"]))`
from `src.comment_status` with Python's `datetime` class. Compare the returned
status, summary and day counts with the response. The retrieval timestamp
may differ from the calculation time.

All reviews start pending. Compare against independently verified source
records and record corrections before scoring. No output status is an
accuracy score. Historical tool results remain separate. No live agent
scores or no-tool comparison are included in this milestone.
