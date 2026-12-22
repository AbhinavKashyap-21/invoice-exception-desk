"""A real worker process for the crash tests: `crash_worker.py FOLDER ERP_URL SKIP_SECONDS [STOP_AT]`.

It ends at once, with no clean-up, when it reaches the step STOP_AT. SKIP_SECONDS moves its clock on, so that
the leases of an earlier, dead worker have run out.
"""

import os
import sys
import time
from pathlib import Path

import httpx
from helpers import KnownReader

from desk.erp.client import ErpClient
from desk.workflow.service import Desk
from desk.workflow.store import Store
from desk.workflow.worker import Worker

folder, url, skip = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3])
stop_at = sys.argv[4] if len(sys.argv) > 4 else None


def checkpoint(name: str) -> None:
    if name == stop_at:
        os._exit(137)


store = Store(folder / "desk.db", lambda: time.time() + skip)
erp = ErpClient(httpx.Client(base_url=url), attempts=6, sleep=lambda s: time.sleep(min(s, 0.02)))
worker = Worker(Desk(store, folder / "files", erp), KnownReader(folder / "answers.json"), checkpoint)
while worker.run_once():
    pass
