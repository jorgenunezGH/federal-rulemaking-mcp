"""Run the golden questions in isolated conversations and persist each trace."""

import asyncio
import csv
import hashlib
import json
import os
import subprocess
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv

from .research import PROMPT, complete, discover, now, research

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evaluations/golden_dataset.csv"


def revision():
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL, text=True
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


async def attempt(query, client, tools, ask, trace, redact, prompt):
    trace["final_response_complete"] = False
    try:
        answer = await research(query, client, tools, ask, trace, redact, prompt=prompt)
        trace["answer"] = answer
        trace["final_response_complete"] = True
        status = answer["status"]
    except Exception as error:  # noqa: BLE001 - isolate failed questions
        # Keep partial evidence but never serialize exception bodies or headers.
        status = "error"
        trace["error"] = type(error).__name__
        if getattr(error, "response", None) is not None:
            trace["http_status"] = error.response.status_code
    return status


async def run(client, ask, model, output, secrets=()):
    def redact(value):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[REDACTED]")
        return value

    tools = await discover(client)
    run_id = uuid4().hex
    meta = {
        "run_id": run_id,
        "commit": revision(),
        "requested_model": model,
        "dataset_sha256": hashlib.sha256(DATA.read_bytes()).hexdigest(),
        "prompt_sha256": hashlib.sha256(PROMPT.encode()).hexdigest(),
    }
    with DATA.open(encoding="utf-8-sig", newline="") as file:
        queries = [row["query"] for row in csv.DictReader(file)]
    if len(queries) != 12 or any(not q.strip() for q in queries):
        raise ValueError("Expected 12 golden questions")
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = output / f"{run_id}.jsonl"
    print(path)
    failures = 0
    with path.open("x", encoding="utf-8") as file:
        for i, query in enumerate(queries, 1):
            trace = dict(
                meta,
                question_id=f"G{i:03}",
                query=query,
                started=now(),
                calls=[],
                models=[],
                review="pending",
            )
            status = await attempt(query, client, tools, ask, trace, redact, PROMPT)
            failures += status == "error"
            trace.update(status=status, finished=now())
            file.write(redact(json.dumps(trace)) + "\n")
            file.flush()
            print(trace["question_id"], status)
    return int(bool(failures))


async def main():
    load_dotenv(ROOT / ".env")
    names = ["OPENAI_API_KEY", "REGULATIONS_API_KEY", "OPENAI_MODEL"]
    missing = [
        key for key in names if os.getenv(key, "").strip() in ("", "your_api_key_here")
    ]
    if missing:
        raise SystemExit("Missing " + ", ".join(missing))
    key, reg_key, model = [os.environ[name] for name in names]
    from mcp.client import Client

    from src.server import mcp

    async def ask(messages, tools):
        return await asyncio.to_thread(complete, messages, tools, model, key)

    async with Client(mcp, read_timeout_seconds=30) as client:
        return await run(
            client, ask, model, ROOT / "evaluations/traces", (key, reg_key)
        )


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
