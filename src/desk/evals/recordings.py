"""Saved model answers, so that CI can score the real answers without access to a model.

Each file belongs to one prompt, schema and choice of models (its fingerprint), and each answer to one
invoice. When any of them changes, the saved answers no longer count and must be recorded again.
"""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from desk.extract.llm import Reply
from desk.trace import span


class Outdated(Exception):
    """The saved answers do not belong to this prompt or these invoices."""


def invoice_mark(case: dict) -> str:
    return hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()[:16]


class Recorder:
    """Passes questions on to a model and keeps the answers for one case."""

    def __init__(self, model, case: dict, kept: list[dict]):
        self.model, self.case, self.kept = model, case, kept

    def ask(self, *args) -> Reply:
        reply = self.model.ask(*args)
        self.kept.append({"case": self.case["id"], "invoice": invoice_mark(self.case)} | asdict(reply))
        return reply


class Player:
    """Answers from a recording."""

    def __init__(self, name: str, case: dict, answers: dict):
        self.name, self.case, self.answers = name, case, answers

    def ask(self, *args) -> Reply:
        kept = self.answers.get((self.case["id"], self.name))
        if kept is None or kept["invoice"] != invoice_mark(self.case):
            raise Outdated(f"no answer of {self.name} for this version of {self.case['id']}")
        reply = Reply(**{k: v for k, v in kept.items() if k not in ("case", "invoice")})
        with span("model", self.name) as call:
            call.attempts, call.seconds = 1, reply.seconds
            call.input_tokens, call.output_tokens = reply.input_tokens, reply.output_tokens
        return reply


def save(path: Path, fingerprint: str, kept: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = sorted(kept, key=lambda r: (r["case"], r["model"]))
    rows = [{"fingerprint": fingerprint}, *kept]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="\n")


def load(path: Path, fingerprint: str) -> dict:
    if not path.exists():
        raise Outdated(f"{path} does not exist")
    head, *rows = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
    if head["fingerprint"] != fingerprint:
        raise Outdated(f"{path.name} belongs to {head['fingerprint']}, but the prompt is now {fingerprint}")
    return {(r["case"], r["model"]): r for r in rows}
