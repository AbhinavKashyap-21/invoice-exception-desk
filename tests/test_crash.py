"""The "done when" test of Phase 3: kill the worker at every step; lose nothing and post nothing twice."""

import os
import random
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import uvicorn
from helpers import make, pdf, save_answers

from desk.erp.server import Faults, create_app
from desk.synth.__main__ import merge_erp
from desk.workflow.service import Desk
from desk.workflow.store import Store
from desk.workflow.worker import CHECKPOINTS, LEASE

SCRIPT = Path(__file__).with_name("crash_worker.py")


class Setup:
    def __init__(self, folder: Path, cases, faults=None):
        self.folder, self.cases = folder, cases
        self.store = Store(folder / "desk.db")
        desk = Desk(self.store, folder / "files", None)
        self.ids = [desk.ingest(pdf(c), "cleo")[0] for c in cases]
        save_answers(folder / "answers.json", cases)
        self.app = create_app(merge_erp(cases), faults)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.server = uvicorn.Server(uvicorn.Config(self.app, port=port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        while not self.server.started:
            time.sleep(0.01)

    def worker(self, skip: float, *stop_at: str) -> subprocess.Popen:
        args = [sys.executable, str(SCRIPT), str(self.folder), self.url, str(skip), *stop_at]
        env = os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)}
        return subprocess.Popen(args, env=env)

    def steps_done(self) -> int:
        return self.store.rows("SELECT COUNT(*) AS n FROM audit_events")[0]["n"]

    def check(self) -> None:
        self.server.should_exit = True
        self.thread.join(10)
        states = [self.store.case(i)["state"] for i in self.ids]
        assert states == ["in_review" if c.expected else "posted" for c in self.cases]
        posted = Counter(p["invoice_number"] for p in self.app.state.posted)
        assert posted == Counter(c.invoice["invoice_number"] for c in self.cases if not c.expected)
        actions = self.store.rows("SELECT case_id, action FROM audit_events")
        assert max(Counter((a["case_id"], a["action"]) for a in actions).values()) == 1
        assert self.store.check_audit() is None


def test_a_worker_killed_at_every_step_loses_and_repeats_nothing(tmp_path):
    def run(step):
        folder = tmp_path / step
        setup = Setup(folder, [make(index=1), make("price_high", 2), make(index=3)])
        assert setup.worker(0, step).wait(60) == 137, f"never reached {step}"
        assert setup.worker(LEASE + 1).wait(60) == 0
        setup.check()

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(run, CHECKPOINTS))


def test_two_workers_killed_at_random_while_the_erp_misbehaves(tmp_path):
    cases = [make(index=i) for i in range(30)] + [make("bank_changed", i) for i in range(30, 36)]
    setup = Setup(tmp_path, cases, Faults(rate_limit=0.05, unavailable=0.05, lost_reply=0.1, seed=5))
    rng, killed, turn = random.Random(5), 0, 0
    while True:
        # Killed after some progress, not after some time: a fast machine does all the work in a second.
        kill_at = setup.steps_done() + rng.randint(3, 12)
        workers = [setup.worker(turn * (LEASE + 1)) for _ in range(2)]
        if turn < 6:
            while setup.steps_done() < kill_at and any(w.poll() is None for w in workers):
                time.sleep(0.002)
            time.sleep(rng.uniform(0, 0.02))
            for w in workers:
                killed += w.poll() is None
                w.kill()
        assert all(w.wait(60) is not None for w in workers)
        turn += 1
        busy = "SELECT id FROM cases WHERE state IN ('received', 'extracted', 'approved')"
        if turn > 6 and not setup.store.rows(busy):
            break
        assert turn < 20
    assert killed >= 10  # of 12
    setup.check()


def test_the_check_above_notices_a_double_posting(tmp_path):
    setup = Setup(tmp_path, [make(index=1)])
    assert setup.worker(0).wait(60) == 0
    setup.app.state.posted.append(setup.app.state.posted[-1])
    with pytest.raises(AssertionError):
        setup.check()
