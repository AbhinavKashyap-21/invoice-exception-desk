"""A load test of everything but the models: `python -m desk.load`. Takes about a minute.

It starts a mock ERP that fails now and then, the API and several worker processes, sends invoices as fast as
they are taken while people keep opening the queue, and then checks that every invoice ended where it should.
The models are replaced by the right answers after a chosen wait, so the result is the desk's own speed.
"""

import argparse
import hashlib
import json
import logging
import multiprocessing
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import httpx
import uvicorn

from desk.api import create_app
from desk.erp.client import ErpClient
from desk.erp.server import Faults
from desk.erp.server import create_app as create_erp
from desk.extract.llm import Reply
from desk.extract.reader import InvoiceReader
from desk.synth.__main__ import merge_erp
from desk.synth.render import render
from desk.synth.scenarios import build_case
from desk.trace import span
from desk.workflow.access import add_user
from desk.workflow.metrics import numbers, percentile
from desk.workflow.service import Desk
from desk.workflow.store import Store
from desk.workflow.worker import Worker

MIX = ("clean", "price_within_tolerance", "part_delivery", "clean", "price_high", "bank_changed", "no_po")


class RightAnswers:
    """Reads like the real reader, with a model that is always right and takes `wait` seconds."""

    def __init__(self, answers: dict[str, dict], wait: float):
        self.answers, self.wait = answers, wait

    def read(self, path: Path):
        return InvoiceReader(lambda name: _Model(name, self.answers[path.stem], self.wait)).read(path)


class _Model:
    def __init__(self, name: str, answer: dict, wait: float):
        self.name, self.answer, self.wait = name, answer, wait

    def ask(self, *args) -> Reply:
        with span("model", self.name):
            time.sleep(self.wait)
            return Reply(self.answer, self.name, 0, 0, self.wait)


def make_desk(home: str, erp_url: str) -> Desk:
    folder = Path(home)
    http = httpx.Client(base_url=erp_url, timeout=15)
    return Desk(Store(folder / "desk.db"), folder / "files", ErpClient(http, attempts=3))


def work(home: str, erp_url: str, wait: float) -> None:
    logging.disable(logging.CRITICAL)
    answers = json.loads((Path(home) / "answers.json").read_text(encoding="utf-8"))
    Worker(make_desk(home, erp_url), RightAnswers(answers, wait)).run(idle=0.2)


def serve(app) -> str:
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"


def run(count: int, workers: int, wait: float, fault: float, home: str, limit: float = 240) -> dict:
    cases = [
        build_case("load", n, MIX[n % len(MIX)], "scan" if n % 2 else "digital", "classic", 11)
        for n in range(count)
    ]
    folder = Path(home)
    paths = [folder / f"{c.id}.pdf" for c in cases]
    with ProcessPoolExecutor(4) as pool:
        list(pool.map(render, cases, paths, chunksize=8))
    contents = [p.read_bytes() for p in paths]
    answers = {hashlib.sha256(b).hexdigest(): c.invoice for b, c in zip(contents, cases, strict=True)}
    (folder / "answers.json").write_text(json.dumps(answers), encoding="utf-8")

    erp_app = create_erp(merge_erp(cases), Faults(fault, fault, fault))
    before = len(erp_app.state.posted)
    erp_url = serve(erp_app)
    desk = make_desk(home, erp_url)
    api_url = serve(create_app(desk))
    auth = {"Authorization": f"Bearer {add_user(desk.store, 'load', 'clerk')}"}
    done, took = threading.Event(), {"send": [], "open queue": []}

    def timed(kind: str, method: str, path: str, **kwargs) -> httpx.Response:
        start = time.monotonic()
        response = client.request(method, path, **kwargs)
        took[kind].append(time.monotonic() - start)
        response.raise_for_status()
        return response

    def send(content: bytes) -> int:
        return timed("send", "POST", "/cases", content=content).json()["id"]

    def look() -> None:
        while not done.is_set():
            timed("open queue", "GET", "/cases")
            time.sleep(0.5)

    processes = [
        multiprocessing.get_context("spawn").Process(target=work, args=(home, erp_url, wait), daemon=True)
        for _ in range(workers)
    ]
    with httpx.Client(base_url=api_url, headers=auth, timeout=30) as client:
        for p in processes:
            p.start()
        people = [threading.Thread(target=look) for _ in range(3)]
        for p in people:
            p.start()
        try:
            start = time.monotonic()
            with ThreadPoolExecutor(8) as pool:
                sent = list(pool.map(send, contents))
            sending = time.monotonic() - start
            while time.monotonic() - start < limit:
                states = Counter(r["state"] for r in desk.store.rows("SELECT state FROM cases"))
                if not states.keys() - {"posted", "in_review"}:
                    break
                time.sleep(0.2)
            total = time.monotonic() - start
        finally:
            done.set()
            for p in people:
                p.join()
            for p in processes:
                p.terminate()
                p.join()
    wrong = [
        f"{case.id}: {desk.store.case(i)['state']}"
        for i, case in zip(sent, cases, strict=True)
        if desk.store.case(i)["state"] != ("in_review" if case.expected else "posted")
    ]
    posted = Counter((p["vendor_id"], p["invoice_number"]) for p in erp_app.state.posted[before:])
    clean = sum(not c.expected for c in cases)
    found = numbers(desk.store)["calls"]
    return {
        "invoices": count,
        "workers": workers,
        "model_wait_s": wait,
        "erp_fault_rate": round(1 - (1 - fault) ** 3, 3),
        "sent_per_minute": round(count / sending * 60),
        "finished_per_minute": round(count / total * 60),
        "seconds": round(total, 1),
        "wrong_end": wrong,
        "posted": posted.total(),
        "should_be_posted": clean,
        "posted_twice": sum(n - 1 for n in posted.values()),
        "audit_intact": desk.store.check_audit() is None,
        "erp_attempts_beyond_the_first": sum(
            v["attempts"] - v["calls"] for k, v in found.items() if k.startswith("erp")
        ),
        "request_ms": {
            k: {"count": len(v)} | {f"p{q}": round(percentile(v, q / 100) * 1000) for q in (50, 95)}
            for k, v in took.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--invoices", type=int, default=210)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--wait", type=float, default=0.0, help="seconds a model takes")
    parser.add_argument("--fault", type=float, default=0.02, help="chance of each of the three ERP faults")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    with tempfile.TemporaryDirectory(prefix="desk-load-", ignore_cleanup_errors=True) as home:
        result = run(args.invoices, args.workers, args.wait, args.fault, home)
    print(json.dumps(result, indent=1))
    good = not result["wrong_end"] and not result["posted_twice"] and result["audit_intact"]
    raise SystemExit(0 if good and result["posted"] == result["should_be_posted"] else 1)


if __name__ == "__main__":
    main()
