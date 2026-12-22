"""The whole desk in one process, for trying it out: a mock ERP, a worker and the screen, on made-up invoices.

`python -m desk demo` starts from an empty temporary folder each time. It needs `python -m desk.synth` first.
Model answers come from data/cache when they are there; otherwise the models are called.
"""

import json
import logging
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn

from desk.api import create_app
from desk.erp.client import ErpClient
from desk.erp.server import create_app as create_erp
from desk.extract.llm import Model
from desk.extract.reader import InvoiceReader
from desk.workflow.access import add_user
from desk.workflow.service import Desk
from desk.workflow.store import Store
from desk.workflow.worker import Worker


def run(port: int, data: Path = Path("data")) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not (data / "dev/labels.json").exists():
        raise SystemExit("Run `python -m desk.synth` first: it makes the invoices.")
    erp = uvicorn.Server(
        uvicorn.Config(
            create_erp(json.loads((data / "dev/erp.json").read_text(encoding="utf-8"))),
            port=0,
            log_level="warning",
        )
    )
    threading.Thread(target=erp.run, daemon=True).start()
    while not erp.started:
        time.sleep(0.05)
    erp_port = erp.servers[0].sockets[0].getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="desk-", ignore_cleanup_errors=True) as folder:
        http = httpx.Client(base_url=f"http://127.0.0.1:{erp_port}", timeout=15)
        desk = Desk(Store(Path(folder) / "desk.db"), Path(folder) / "files", ErpClient(http, attempts=3))
        labels = json.loads((data / "dev/labels.json").read_text(encoding="utf-8"))
        seen: set[tuple] = set()
        for case in labels:  # one digital and one scanned invoice for each scenario
            if (case["scenario"], case["route"]) not in seen:
                seen.add((case["scenario"], case["route"]))
                desk.ingest((data / f"dev/{case['id']}.pdf").read_bytes(), "demo")
        broken = b"%PDF-1.7\nthis file was cut off"
        desk.ingest(broken, "demo")
        reader = InvoiceReader(lambda name: Model(name, cache=data / "cache"))
        threading.Thread(target=Worker(desk, reader).run, daemon=True).start()
        for name, role in (("Cleo", "clerk"), ("Mo", "manager"), ("Ada", "auditor")):
            link = f"http://127.0.0.1:{port}/#token={add_user(desk.store, name, role)}"
            print(f"{role:>8}: {link}", flush=True)
        uvicorn.run(create_app(desk), port=port, log_level="warning")
