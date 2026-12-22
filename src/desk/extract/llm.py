"""One call to a hosted model: content and a JSON schema in, a dict out. Evaluation can cache the replies."""

import hashlib
import json
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from desk.trace import Span, span

RETRY_WAITS = (2, 6)


class ModelError(Exception):
    """The model did not give a usable reply after every retry."""


@dataclass
class Reply:
    data: dict
    model: str
    input_tokens: int
    output_tokens: int
    seconds: float


def databricks_post(model: str, body: dict) -> dict:
    """Uses the logged-in Databricks CLI, so no key is stored here. The body goes in a file: images are too
    long for a Windows command line."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "body.json"
        path.write_text(json.dumps(body), encoding="utf-8")
        run = subprocess.run(
            ["databricks", "api", "post", f"/serving-endpoints/{model}/invocations", "--json", f"@{path}"],
            capture_output=True,
            encoding="utf-8",
            timeout=120,
        )
    if run.returncode:
        raise RuntimeError(run.stderr.strip()[:300])
    return json.loads(run.stdout)


class Model:
    def __init__(
        self,
        name: str,
        post: Callable[[str, dict], dict] = databricks_post,
        cache: Path | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.name, self.post, self.cache, self.sleep = name, post, cache, sleep

    def ask(self, content: str | list, schema: dict, system: str) -> Reply:
        with span("model", self.name) as call:
            reply = self._ask(content, schema, system, call)
            call.input_tokens, call.output_tokens = reply.input_tokens, reply.output_tokens
            return reply

    def _ask(self, content: str | list, schema: dict, system: str, call: Span) -> Reply:
        body = {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "max_tokens": 5000,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "invoice", "strict": True, "schema": schema},
            },
        }
        key = hashlib.sha256(json.dumps([self.name, body], sort_keys=True).encode()).hexdigest()
        saved = self.cache / f"{key}.json" if self.cache else None
        if saved and saved.exists():
            return Reply(**json.loads(saved.read_text(encoding="utf-8")))
        problem = ""
        for wait in (*RETRY_WAITS, None):
            start = time.monotonic()
            call.attempts += 1
            try:
                reply = self.post(self.name, body)
                data = json.loads(reply["choices"][0]["message"]["content"])
                if not isinstance(data, dict):
                    raise ValueError("not a JSON object")
            except (RuntimeError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
                problem = f"{type(error).__name__}: {error}"[:300]
                if wait is not None:
                    self.sleep(wait)
                continue
            usage = reply.get("usage") or {}
            result = Reply(
                data,
                self.name,
                usage.get("prompt_tokens", 0),
                usage.get("completion_tokens", 0),
                round(time.monotonic() - start, 2),
            )
            if saved:
                saved.parent.mkdir(parents=True, exist_ok=True)
                saved.write_text(json.dumps(asdict(result)), encoding="utf-8")
            return result
        raise ModelError(f"{self.name}: {problem}")
