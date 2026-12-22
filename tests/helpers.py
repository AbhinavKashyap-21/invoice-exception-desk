"""Shared by the workflow tests: a desk on a temporary folder, and a reader that knows the answers."""

import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

from desk import parse
from desk.erp.client import ErpClient
from desk.erp.server import create_app
from desk.extract.llm import Reply
from desk.extract.reader import Reading
from desk.synth.__main__ import merge_erp
from desk.synth.scenarios import build_case
from desk.workflow.service import Desk, User
from desk.workflow.store import Store
from desk.workflow.worker import Worker

CLERK, CLERK2 = User("cleo", "clerk"), User("cai", "clerk")
MANAGER = User("mo", "manager")


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class KnownReader:
    """Reads the answer for a file from a JSON file, by the file's hash. No model is needed."""

    def __init__(self, answers: Path):
        self.answers = json.loads(answers.read_text(encoding="utf-8"))

    def read(self, path):
        raw = self.answers[hashlib.sha256(path.read_bytes()).hexdigest()]
        return Reading(parse.invoice(raw), "digital", [Reply(raw, "fake", 1, 1, 0.1)])


def pdf(case) -> bytes:
    return b"%PDF-1.7 " + json.dumps(case.invoice).encode()


class Bench:
    """Everything needed to push cases through the desk in one process."""

    def __init__(self, folder: Path, cases, faults=None):
        self.cases, self.clock = cases, Clock()
        self.data = merge_erp(cases)
        self.app = create_app(self.data, faults)
        self.erp = ErpClient(TestClient(self.app), attempts=2, sleep=lambda s: None, clock=self.clock)
        self.store = Store(folder / "desk.db", self.clock)
        self.desk = Desk(self.store, folder / "files", self.erp)
        answers = folder / "answers.json"
        save_answers(answers, cases)
        self.worker = Worker(self.desk, KnownReader(answers))

    def send(self, case, copy=b"") -> int:
        content = pdf(case) + copy
        self.worker_answers()[hashlib.sha256(content).hexdigest()] = case.invoice
        return self.desk.ingest(content, "cleo")[0]

    def worker_answers(self):
        return self.worker.reader.answers

    def drain(self) -> None:
        while self.worker.run_once():
            pass

    def state(self, case_id: int) -> str:
        return self.store.case(case_id)["state"]

    def codes(self, case_id: int) -> set[str]:
        return {f["code"] for f in self.store.latest_decision(case_id)["findings"]}

    def version(self, case_id: int) -> int:
        return self.store.case(case_id)["version"]


def save_answers(path: Path, cases) -> None:
    path.write_text(json.dumps({hashlib.sha256(pdf(c)).hexdigest(): c.invoice for c in cases}))


def make(scenario="clean", index=0):
    return build_case("dev", index, scenario, "digital", "classic", 1)
