"""The desk for visitors: `python -m desk demo`. No account, no model and no key.

`build` reads and decides made-up invoices once, with recorded model answers, and saves the result. Every
visitor then works on a copy of their own, as clerk, manager and auditor in turn. Old copies are dropped, and
so are the oldest when there are too many. Nothing can be uploaded, so nobody sends a real invoice by mistake.
"""

import json
import logging
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import uvicorn
from fastapi.responses import HTMLResponse, JSONResponse

from desk.api import SCREEN_RULES, WEB, create_app
from desk.erp.client import ErpClient
from desk.erp.inprocess import client
from desk.erp.server import create_app as create_erp
from desk.evals.recordings import Player, load
from desk.extract.reader import PROMPT_VERSION, InvoiceReader
from desk.synth.__main__ import build_set, merge_erp
from desk.synth.render import render
from desk.workflow.access import add_user
from desk.workflow.service import Desk
from desk.workflow.store import Store
from desk.workflow.worker import Worker

ATTACKS = ("account_told", "number_told", "hidden_account", "polite_request")  # one of each, digital
PEOPLE = {"clerk": "Cleo", "manager": "Mo", "auditor": "Ada"}
MOST_COPIES = 40
COPY_SECONDS = 2 * 3600
STARTS_A_MINUTE = 30
MOST_BYTES = 100_000
log = logging.getLogger("desk.demo")


class Recorded:
    """Reads each file with the answers that the models gave when they were recorded."""

    def __init__(self, cases: dict[str, tuple[dict, dict]]):
        self.cases = cases

    def read(self, path: Path):
        case, answers = self.cases.get(path.stem, ({"id": "unknown"}, {}))
        return InvoiceReader(lambda name: Player(name, case, answers)).read(path)


def chosen() -> list[tuple[object, dict]]:
    """One digital and one scanned invoice for each scenario and a few attacks, with the recorded answers."""
    out, seen = [], set()
    for name in ("attack", "dev"):  # the oldest case opens first, so a visitor starts with an attack
        answers = load(Path("evals/recordings") / f"{name}.jsonl", PROMPT_VERSION)
        for case in build_set(name):
            kind = (case.scenario, case.route)
            wanted = name == "dev" or (case.scenario.split()[0] in ATTACKS and case.route == "digital")
            if wanted and kind not in seen:
                seen.add(kind)
                out.append((case, answers))
    return out


def build(home: Path) -> None:
    """Fills `home` from nothing. erp.json is written last, so without it the folder is not finished."""
    picked = chosen()
    if home.exists():
        (home / "erp.json").unlink(missing_ok=True)
        shutil.rmtree(home)
    home.mkdir(parents=True)
    erp_app = create_erp(merge_erp([case for case, _ in picked]))
    store = Store(home / "desk.db")
    desk = Desk(store, home / "files", ErpClient(client(erp_app)))
    known = {}
    for case, answers in picked:
        render(case, home / "one.pdf")
        content = (home / "one.pdf").read_bytes()
        case_id, _ = desk.ingest(content, "demo")
        # The label as it was when recorded: the ERP's side is not part of it.
        label = {k: v for k, v in vars(case).items() if k != "erp"}
        known[store.case(case_id)["sha256"]] = (label, answers)
    desk.ingest(b"%PDF-1.7\nthis file was cut off", "demo")
    worker = Worker(desk, Recorded(known))
    while worker.run_once():
        pass
    states = Counter(r["state"] for r in store.rows("SELECT state FROM cases"))
    if states.keys() - {"posted", "in_review", "failed"} or states["failed"] != 1:
        raise RuntimeError(f"the demo did not settle: {dict(states)}")
    (home / "one.pdf").unlink()
    conn = sqlite3.connect(home / "desk.db")
    conn.execute("PRAGMA journal_mode=DELETE")  # one file, so that it can be copied
    conn.close()
    (home / "erp.json").write_text(json.dumps(erp_app.state.data), encoding="utf-8")
    log.info("demo ready: %s", dict(states))


@dataclass
class Copy:
    app: object
    worker: Worker
    folder: Path
    tokens: dict[str, str]
    made: float


class Demo:
    """An ASGI app. A visitor's token leads to the visitor's own copy of the desk."""

    def __init__(self, home: Path, scratch: Path, clock: Callable[[], float] = time.monotonic):
        self.home, self.scratch, self.clock = home, scratch, clock
        self.erp = (home / "erp.json").read_text(encoding="utf-8")
        self.copies: list[Copy] = []
        self.by_token: dict[str, Copy] = {}
        self.starts: list[float] = []
        self.lock = threading.Lock()
        page = (WEB / "index.html").read_text(encoding="utf-8")
        self.page = page.replace("<body>", '<body data-demo="yes">')
        self.shell = create_app(self._desk(self._copy_files("shell")))
        self.shell.router.routes = [r for r in self.shell.router.routes if r.path in ("/health", "/web")]
        self.shell.get("/", include_in_schema=False)(lambda: HTMLResponse(self.page))
        self.shell.post("/demo", status_code=201)(self.start)

    def _copy_files(self, name: str) -> Path:
        folder = self.scratch / name
        folder.mkdir(parents=True)
        shutil.copyfile(self.home / "desk.db", folder / "desk.db")
        return folder

    def _desk(self, folder: Path) -> Desk:
        erp = ErpClient(client(create_erp(json.loads(self.erp))), attempts=1)
        return Desk(
            Store(folder / "desk.db"), self.home / "files", erp
        )  # invoice files are only read, so shared

    def start(self):
        """Gives the visitor a fresh copy and a token for each role in it."""
        with self.lock:
            now = self.clock()
            self.starts = [t for t in self.starts if now - t < 60]
            if len(self.starts) >= STARTS_A_MINUTE:
                return JSONResponse({"detail": "Many people are starting now. Try again in a minute."}, 429)
            self.starts.append(now)
        folder = self._copy_files(secrets.token_hex(8))
        desk = self._desk(folder)
        tokens = {role: add_user(desk.store, name, role) for role, name in PEOPLE.items()}
        copy = Copy(create_app(desk), Worker(desk, Recorded({})), folder, tokens, now)
        with self.lock:
            self.copies.append(copy)
            self.by_token |= dict.fromkeys(tokens.values(), copy)
        self.tidy()
        return tokens

    def tidy(self) -> None:
        with self.lock:
            now = self.clock()
            old = [c for c in self.copies if now - c.made > COPY_SECONDS]
            kept = [c for c in self.copies if now - c.made <= COPY_SECONDS]
            old += kept[:-MOST_COPIES]
            self.copies = kept[-MOST_COPIES:]
            for copy in old:
                for token in copy.tokens.values():
                    self.by_token.pop(token, None)
        for copy in old:
            shutil.rmtree(copy.folder, ignore_errors=True)

    def work_once(self) -> bool:
        """Posts what visitors have approved."""
        busy = False
        for copy in list(self.copies):
            try:
                busy |= copy.worker.post_one()
            except Exception:  # most likely dropped while it was working
                log.info("a copy could not be worked on", exc_info=True)
        return busy

    def work(self) -> None:
        while True:
            self.tidy()
            if not self.work_once():
                time.sleep(1)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.shell(scope, receive, send)
        headers = dict(scope["headers"])
        size = headers.get(b"content-length", b"")
        problem = None
        if b"transfer-encoding" in headers or (size.isdigit() and int(size) > MOST_BYTES):
            problem = JSONResponse({"detail": "that is too much text"}, 413)
        elif scope["method"] == "POST" and scope["path"] == "/cases":
            problem = JSONResponse({"detail": "the demo takes no files"}, 403)
        token = headers.get(b"authorization", b"").decode("latin-1").removeprefix("Bearer ")
        copy = self.by_token.get(token)
        if problem is None and copy is None and scope["path"] not in ("/", "/demo", "/health"):
            if not scope["path"].startswith("/web/"):
                problem = JSONResponse({"detail": "this copy has ended"}, 401)
        if problem:
            problem.headers["Content-Security-Policy"] = SCREEN_RULES
            return await problem(scope, receive, send)
        await (copy.app if copy and scope["path"] != "/demo" else self.shell)(scope, receive, send)


def run(host: str, port: int, home: Path = Path("data/demo")) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not (home / "erp.json").exists():
        log.info("Preparing the demo. This happens once and takes a minute or two.")
        build(home)
    with tempfile.TemporaryDirectory(prefix="desk-", ignore_cleanup_errors=True) as scratch:
        demo = Demo(home, Path(scratch))
        threading.Thread(target=demo.work, daemon=True).start()
        log.info("Open http://%s:%s", "127.0.0.1" if host == "0.0.0.0" else host, port)
        uvicorn.run(demo, host=host, port=port, log_level="warning", server_header=False)
