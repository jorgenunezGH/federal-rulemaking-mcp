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
URL and check for later changes. For dates, use the recorded retrieval
time. Review late-comment eligibility separately from formal deadlines.

* **answered** means every claim references an available record and fields.
  URLs come from the tool and must match the record type and identifier.
  A reference can still be irrelevant, null or misinterpreted.
* **declined** and **abstained** require a reason. Check the call history
  for unnecessary retrieval, failures or a genuine absence of matches.
* **error** includes invalid references, malformed output and execution
  failures. Inspect partial calls and the error type. The runner continues
  and exits nonzero if any question failed.

All reviews start pending. Compare against independently verified source
records and record corrections before scoring. No output status is an
accuracy score. Historical tool results remain separate. No live agent
scores or no-tool comparison are included in this milestone.
