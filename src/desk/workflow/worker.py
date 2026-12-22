"""Moves cases forward: read, decide, post. Safe to kill at any moment, and safe to run twice.

Each step does its slow work first and then commits once. After a crash the lease runs out and the step is
repeated from the last commit. Repeating a read costs a model call; the idempotency key makes repeating a post
harmless.
"""

import json
import logging
import time
from collections.abc import Callable

from desk import parse
from desk.erp.client import ErpError, ErpRefused
from desk.extract.pages import prepare
from desk.extract.reader import MAX_PAGES, PROMPT_VERSION, UnreadableDocument
from desk.trace import tracing
from desk.workflow.service import CannotApprove, Desk
from desk.workflow.store import Conflict

LEASE = 600  # longer than the slowest read, model retries included
READ_ATTEMPTS = 4
POST_ATTEMPTS = 8
CHECKPOINTS = (
    "case_claimed", "read", "read_saved", "decided", "posting_claimed", "posted", "posting_saved",
)  # fmt: skip
log = logging.getLogger("desk.worker")


class Worker:
    def __init__(self, desk: Desk, reader, checkpoint: Callable[[str], None] = lambda name: None):
        """`checkpoint` is called between steps. The crash tests stop the process there."""
        self.desk, self.store, self.reader, self.checkpoint = desk, desk.store, reader, checkpoint

    def run_once(self) -> bool:
        """Does one piece of work. False when there is nothing to do now."""
        return self.post_one() or self.case_one()

    def run(self, idle: float = 1.0) -> None:
        while True:
            try:
                if not self.run_once():
                    time.sleep(idle)
            except Exception:  # one bad case must not stop the rest; its lease will run out
                log.exception("step failed")
                time.sleep(idle)

    def case_one(self) -> bool:
        case = self.store.claim("cases", LEASE)
        if case is None:
            return False
        self.checkpoint("case_claimed")
        try:
            if case["state"] == "received":
                self._read(case)
            else:
                self._decide(case)
        except Conflict:
            log.info("case %s was changed by someone else", case["id"])
        return True

    def _read(self, case: dict) -> None:
        self._picture(case)
        try:
            with tracing(self.store, case["id"], "read"):
                reading = self.reader.read(self.desk.file(case))
        except UnreadableDocument as error:
            return self._fail(case, str(error))
        except Exception as error:  # model down, or a file that breaks the parser
            log.warning("case %s could not be read: %s", case["id"], error)
            if case["attempts"] + 1 >= READ_ATTEMPTS:
                return self._fail(case, f"{type(error).__name__}: {error}"[:300])
            return self.store.retry_later("cases", case, f"{type(error).__name__}: {error}")
        self.checkpoint("read")
        with self.store.write() as conn:
            conn.executemany(
                "INSERT INTO extractions (case_id, model, prompt_version, data, input_tokens, output_tokens,"
                " seconds) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        case["id"],
                        r.model,
                        PROMPT_VERSION,
                        json.dumps(r.data),
                        r.input_tokens,
                        r.output_tokens,
                        r.seconds,
                    )
                    for r in reading.replies
                ],
            )
            self.store.move(
                conn,
                case,
                "extracted",
                "worker",
                "read",
                {"route": reading.route, "models": [r.model for r in reading.replies]},
                route=reading.route,
                invoice=json.dumps(parse.dump(reading.invoice)),
                doubts=json.dumps(reading.invoice.doubts),
            )
        self.checkpoint("read_saved")

    def _picture(self, case: dict) -> None:
        """Page images for the review screen. Without them the person can still open the file itself."""
        try:
            prepare(self.desk.file(case), self.desk.page_folder(case), MAX_PAGES)
        except Exception as error:
            log.warning("case %s has no page images: %s", case["id"], error)

    def _fail(self, case: dict, problem: str) -> None:
        with self.store.write() as conn:
            self.store.move(
                conn, case, "failed", "worker", "unreadable", {"problem": problem}, problem=problem
            )

    def _decide(self, case: dict) -> None:
        try:
            self.desk.decide(case)
        except (
            ErpError,
            CannotApprove,
        ) as error:  # the ERP being down is not the invoice's fault: keep trying
            return self.store.retry_later("cases", case, str(error))
        self.checkpoint("decided")

    def post_one(self) -> bool:
        item = self.store.claim("outbox", LEASE)
        if item is None:
            return False
        self.checkpoint("posting_claimed")
        try:
            with tracing(self.store, item["case_id"], "post"):
                erp_id = self.desk.erp.send_posting(item["key"], json.loads(item["body"]))
        except ErpRefused as error:  # nothing was saved there, so a person can take over
            self._close(item, "refused", "in_review", "posting_refused", problem=str(error))
        except ErpError as error:
            if item["attempts"] + 1 >= POST_ATTEMPTS:
                self._close(item, "failed", "post_failed", "posting_failed", problem=str(error))
            else:
                self.store.retry_later("outbox", item, str(error))
        else:
            self.checkpoint("posted")
            self._close(item, "sent", "posted", "posted", erp_id=erp_id)
            self.checkpoint("posting_saved")
        return True

    def _close(self, item: dict, status: str, state: str, action: str, **columns) -> None:
        with self.store.write() as conn:
            now = conn.execute("SELECT status FROM outbox WHERE id = ?", (item["id"],)).fetchone()
            if now["status"] != "pending":
                return  # another worker finished it
            conn.execute("UPDATE outbox SET status = ?, lease_until = 0 WHERE id = ?", (status, item["id"]))
            case = conn.execute("SELECT * FROM cases WHERE id = ?", (item["case_id"],)).fetchone()
            self.store.move(conn, dict(case), state, "worker", action, dict(columns), **columns)
