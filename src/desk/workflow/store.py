"""The database: cases, decisions, the outbox and the audit log.

Every change to a case goes through `move`, which checks that the move is allowed and that nobody else
changed the case first, and writes the audit event in the same transaction. SQLite; one writer at a time.
"""

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import astuple
from pathlib import Path

MOVES = {
    "received": {"extracted", "failed"},
    "extracted": {"approved", "in_review"},
    "failed": {"in_review", "rejected"},
    "in_review": {"in_review", "approved", "rejected"},
    "approved": {"posted", "post_failed", "in_review"},
    "post_failed": {"approved"},
    "posted": set(),
    "rejected": set(),
}
FIRST_HASH = "0" * 64

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, state TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1, received_at REAL NOT NULL, updated_at REAL NOT NULL,
    route TEXT, invoice TEXT, doubts TEXT NOT NULL DEFAULT '[]', problem TEXT NOT NULL DEFAULT '',
    erp_id TEXT, attempts INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0,
    lease_until REAL NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS cases_state ON cases (state, next_attempt);
CREATE TABLE IF NOT EXISTS extractions (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases, model TEXT NOT NULL,
    prompt_version TEXT NOT NULL, data TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER,
    seconds REAL);
CREATE TABLE IF NOT EXISTS spans (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases, step TEXT NOT NULL, kind TEXT NOT NULL,
    name TEXT NOT NULL, started REAL NOT NULL, seconds REAL NOT NULL, attempts INTEGER NOT NULL,
    input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL, problem TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS spans_case ON spans (case_id);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases, outcome TEXT NOT NULL,
    policy_version TEXT NOT NULL, made_by TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
    settled TEXT NOT NULL DEFAULT '[]', at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS decisions_case ON decisions (case_id);
CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY, decision_id INTEGER NOT NULL REFERENCES decisions, code TEXT NOT NULL,
    severity TEXT NOT NULL, message TEXT NOT NULL, place TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS findings_decision ON findings (decision_id);
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases, user TEXT NOT NULL,
    field TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases, key TEXT NOT NULL,
    body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt REAL NOT NULL DEFAULT 0, lease_until REAL NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS outbox_key ON outbox (key) WHERE status != 'refused';
CREATE TABLE IF NOT EXISTS users (
    name TEXT PRIMARY KEY, role TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY, case_id INTEGER, at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
    detail TEXT NOT NULL, previous TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_events
    BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_events
    BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
"""


class Conflict(Exception):
    """Someone else changed the case first, or it is not in a state that allows this."""


class Store:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path, self.clock = path, clock
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(findings)")}
            if "place" not in columns:  # a database made in Phase 3
                conn.execute("ALTER TABLE findings ADD COLUMN place TEXT NOT NULL DEFAULT ''")
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, isolation_level=None, timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=FULL")  # a commit survives a power cut
        return conn

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """All or nothing. Takes the write lock first, so what is read inside stays true until the commit."""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    def rows(self, sql: str, *args) -> list[dict]:
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, args)]
        finally:
            conn.close()

    def case(self, case_id: int) -> dict | None:
        found = self.rows("SELECT * FROM cases WHERE id = ?", case_id)
        return found[0] if found else None

    def latest_decision(self, case_id: int) -> dict | None:
        return self.latest_decisions([case_id]).get(case_id)

    def latest_decisions(self, case_ids: list[int]) -> dict[int, dict]:
        """The newest decision of each case with its findings. Two queries, however many cases there are."""
        wanted = json.dumps(case_ids)
        conn = self._connect()
        try:
            conn.execute("BEGIN")
            rows = conn.execute(
                "SELECT * FROM decisions WHERE id IN (SELECT MAX(id) FROM decisions"
                " WHERE case_id IN (SELECT value FROM json_each(?)) GROUP BY case_id)",
                (wanted,),
            ).fetchall()
            out = {r["id"]: dict(r) | {"settled": json.loads(r["settled"]), "findings": []} for r in rows}
            findings = conn.execute(
                'SELECT decision_id, code, severity, message, place AS "where" FROM findings'
                " WHERE decision_id IN (SELECT value FROM json_each(?)) ORDER BY id",
                (json.dumps(list(out)),),
            )
            for r in findings:
                out[r["decision_id"]]["findings"].append({k: r[k] for k in r.keys() if k != "decision_id"})
        finally:
            conn.close()
        return {d["case_id"]: d for d in out.values()}

    # Changes. Each takes the open transaction, so that several can commit together.

    def move(self, conn, case: dict, to: str, actor: str, action: str, detail: dict | None = None, **columns):
        """Moves a case as it was read by the caller. `columns` are further values to save with it."""
        now = conn.execute("SELECT state, version FROM cases WHERE id = ?", (case["id"],)).fetchone()
        if now["version"] != case["version"] or to not in MOVES[now["state"]]:
            raise Conflict(f"case {case['id']} is now {now['state']}, version {now['version']}")
        columns = {"attempts": 0, "next_attempt": 0, "lease_until": 0, "problem": ""} | columns
        names = ", ".join(f"{name} = ?" for name in columns)  # names come from code, never from a request
        conn.execute(
            f"UPDATE cases SET state = ?, version = version + 1, updated_at = ?, {names} WHERE id = ?",
            (to, self.clock(), *columns.values(), case["id"]),
        )
        self.audit(conn, case["id"], actor, action, {"from": now["state"], "to": to} | (detail or {}))

    def audit(self, conn, case_id: int | None, actor: str, action: str, detail: dict) -> None:
        last = conn.execute("SELECT hash FROM audit_events ORDER BY id DESC LIMIT 1").fetchone()
        event = [case_id, self.clock(), actor, action, json.dumps(detail, sort_keys=True)]
        event.append(last["hash"] if last else FIRST_HASH)
        conn.execute(
            "INSERT INTO audit_events (case_id, at, actor, action, detail, previous, hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (*event, _hash(event)),
        )

    def save_decision(self, conn, case_id: int, decision, made_by: str, settled=(), reason: str = "") -> None:
        cursor = conn.execute(
            "INSERT INTO decisions (case_id, outcome, policy_version, made_by, reason, settled, at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                case_id,
                decision.outcome,
                decision.policy_version,
                made_by,
                reason,
                json.dumps(list(settled)),
                self.clock(),
            ),
        )
        conn.executemany(
            "INSERT INTO findings (decision_id, code, severity, message, place) VALUES (?, ?, ?, ?, ?)",
            [(cursor.lastrowid, f.code, f.severity, f.message, f.where) for f in decision.findings],
        )

    def save_spans(self, case_id: int, step: str, spans: list) -> None:
        """The calls of one step. They are for watching the system, so they are kept out of the audit log."""
        if spans:
            with self.write() as conn:
                conn.executemany(
                    "INSERT INTO spans (case_id, step, kind, name, started, seconds, attempts, input_tokens,"
                    " output_tokens, problem) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [(case_id, step, *astuple(s)) for s in spans],
                )

    # Work for the worker. A lease lets another worker take over if the first one dies.

    def claim(self, table: str, lease: float) -> dict | None:
        ready = {"cases": "state IN ('received', 'extracted')", "outbox": "status = 'pending'"}[table]
        now = self.clock()
        with self.write() as conn:
            row = conn.execute(
                f"SELECT * FROM {table} WHERE {ready} AND next_attempt <= ? AND lease_until <= ?"
                " ORDER BY next_attempt, id LIMIT 1",
                (now, now),
            ).fetchone()
            if row is None:
                return None
            conn.execute(f"UPDATE {table} SET lease_until = ? WHERE id = ?", (now + lease, row["id"]))
            return dict(row)

    def retry_later(self, table: str, row: dict, problem: str = "") -> None:
        """Frees the row and tries again after a wait that doubles, up to five minutes."""
        wait = min(300, 5 * 2 ** row["attempts"])
        with self.write() as conn:
            conn.execute(
                f"UPDATE {table} SET attempts = attempts + 1, next_attempt = ?, lease_until = 0 WHERE id = ?",
                (self.clock() + wait, row["id"]),
            )
            case_id = row["id"] if table == "cases" else row["case_id"]
            conn.execute("UPDATE cases SET problem = ? WHERE id = ?", (problem[:300], case_id))

    def outstanding(self) -> tuple[int, list[dict]]:
        """Approved invoices the ERP has not confirmed, and a mark that changes when one is added."""
        conn = self._connect()
        try:
            conn.execute("BEGIN")
            mark = self.outbox_mark(conn)
            rows = conn.execute("SELECT body FROM outbox WHERE status IN ('pending', 'failed')").fetchall()
            return mark, [json.loads(r["body"]) for r in rows]
        finally:
            conn.close()

    @staticmethod
    def outbox_mark(conn) -> int:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM outbox").fetchone()[0]

    def check_audit(self) -> int | None:
        """The id of the first event that was changed, or None. Cutting events off the end is only visible by
        comparing the newest hash with a copy kept elsewhere."""
        previous = FIRST_HASH
        for r in self.rows("SELECT * FROM audit_events ORDER BY id"):
            event = [r[k] for k in ("case_id", "at", "actor", "action", "detail", "previous")]
            if r["previous"] != previous or r["hash"] != _hash(event):
                return r["id"]
            previous = r["hash"]
        return None


def _hash(event: list) -> str:
    return hashlib.sha256(json.dumps(event).encode()).hexdigest()
