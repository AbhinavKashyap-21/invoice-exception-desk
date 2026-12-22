"""What can be done to a case: take it in, decide it, correct it, approve it, reject it, retry it."""

import hashlib
import json
import os
import uuid
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

from desk import parse
from desk.assess import Assessment, assess
from desk.domain import TOLD, PostedInvoice, norm_id, norm_invoice_number
from desk.erp.client import ErpClient, ErpError, posting
from desk.extract.pages import places, sheets
from desk.extract.reader import HEADER, Reading
from desk.matching import Erp
from desk.policy import Policy
from desk.trace import tracing
from desk.workflow.store import Conflict, Store

NEEDS_MANAGER = {"BANK_CHANGED", "DUPLICATE_INVOICE", "OVER_LIMIT", "VALUE_IN_NOTE", "VENDOR_BLOCKED"}
# Whoever corrected one of these cannot approve the same case.
SENSITIVE = {"vendor_name", "vendor_tax_id", "bank_account", "currency", "subtotal", "tax", "total", "lines"}
FIELDS = (*HEADER, "lines")


class NotAllowed(Exception):
    """This person may not do this."""


class CannotApprove(Exception):
    """Nobody can approve the case as it stands."""


@dataclass(frozen=True)
class User:
    name: str
    role: str


class WithOutstanding:
    """The ERP plus invoices approved here but not posted yet, so two cannot both use the same goods."""

    def __init__(self, erp: Erp, outstanding: list[dict]):
        self.erp, self.outstanding = erp, outstanding

    def find_vendors(self, tax_id=None, name=None):
        return self.erp.find_vendors(tax_id=tax_id, name=name)

    def purchase_order(self, number):
        order = self.erp.purchase_order(number)
        if order is None:
            return None
        extra: dict[int, Decimal] = {}
        for body in self.outstanding:
            if norm_id(body["po_number"]) == norm_id(order.number):
                for line in body["lines"]:
                    extra[line["line_no"]] = extra.get(line["line_no"], 0) + Decimal(line["quantity"])
        lines = tuple(replace(x, billed=x.billed + extra.get(x.line_no, 0)) for x in order.lines)
        return replace(order, lines=lines)

    def posted_invoices(self, vendor_id):
        return self.erp.posted_invoices(vendor_id) + [
            PostedInvoice(
                b["vendor_id"],
                b["invoice_number"],
                date.fromisoformat(b["invoice_date"]),
                Decimal(b["total"]),
            )
            for b in self.outstanding
            if b["vendor_id"] == vendor_id
        ]


class Desk:
    def __init__(self, store: Store, files: Path, erp: ErpClient, policy: Policy | None = None):
        self.store, self.files, self.erp, self.policy = store, files, erp, policy or Policy()
        files.mkdir(parents=True, exist_ok=True)

    def file(self, case: dict) -> Path:
        return self.files / f"{case['sha256']}.pdf"

    def page_folder(self, case: dict) -> Path:
        return self.files / case["sha256"]

    def ingest(self, content: bytes, actor: str) -> tuple[int, bool]:
        """Saves the file, then opens a case. Returns the case id and whether it is new."""
        sha = hashlib.sha256(content).hexdigest()
        path = self.files / f"{sha}.pdf"
        if not path.exists():
            part = path.with_suffix(f".{uuid.uuid4().hex}.part")
            with part.open("wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(part, path)  # a half-written file never has the final name
        now = self.store.clock()
        with self.store.write() as conn:
            old = conn.execute("SELECT id FROM cases WHERE sha256 = ?", (sha,)).fetchone()
            if old:
                self.store.audit(conn, old["id"], actor, "sent_again", {})
                return old["id"], False
            cursor = conn.execute(
                "INSERT INTO cases (sha256, state, received_at, updated_at) VALUES (?, 'received', ?, ?)",
                (sha, now, now),
            )
            self.store.audit(
                conn, cursor.lastrowid, actor, "received", {"sha256": sha, "bytes": len(content)}
            )
            return cursor.lastrowid, True

    # Deciding

    def look(self, case: dict, trace: bool = True) -> tuple[int, Assessment]:
        """Checks the case against the ERP now. Outstanding invoices are read first: if one is posted in
        between it is counted twice, which can only cause a needless review, never a wrong approval."""
        mark, outstanding = self.store.outstanding()
        invoice = parse.invoice(json.loads(case["invoice"]))
        invoice.doubts = json.loads(case["doubts"])
        reading = Reading(invoice, case["route"])
        with tracing(self.store, case["id"], "check") if trace else nullcontext():
            return mark, assess(reading, WithOutstanding(self.erp, outstanding), self.policy)

    def decide(self, case: dict) -> str:
        """The automatic decision. Returns the new state."""
        while True:
            mark, seen = self.look(case)
            approve = seen.decision.outcome == "approve"
            with self.store.write() as conn:
                if approve and self.store.outbox_mark(conn) != mark:
                    continue  # another invoice was approved meanwhile and may use the same goods: look again
                self.store.save_decision(conn, case["id"], seen.decision, "rules", seen.settled)
                detail = {"codes": sorted(seen.decision.codes), "policy": seen.decision.policy_version}
                detail["settled"] = seen.settled
                if approve:
                    self._queue(conn, case, seen)
                state = "approved" if approve else "in_review"
                self.store.move(conn, case, state, "rules", "decided", detail)
                return state

    def _queue(self, conn, case: dict, seen: Assessment) -> None:
        """The intent to post commits together with the approval, or not at all."""
        key, body = posting(seen.invoice, seen.match)
        taken = conn.execute("SELECT 1 FROM outbox WHERE key = ? AND status != 'refused'", (key,)).fetchone()
        if taken:
            raise CannotApprove("this invoice number was already approved for this vendor")
        conn.execute(
            "INSERT INTO outbox (case_id, key, body) VALUES (?, ?, ?)", (case["id"], key, json.dumps(body))
        )

    # What people do

    def _open(self, case_id: int, version: int, *states: str) -> dict:
        case = self.store.case(case_id)
        if case is None:
            raise KeyError(case_id)
        if case["version"] != version or case["state"] not in states:
            raise Conflict(f"case {case_id} is now {case['state']}, version {case['version']}")
        return case

    def correct(self, case_id: int, version: int, changes: dict, reason: str, user: User) -> None:
        """Saves what the person read on the page and runs the rules again. A person still has to approve."""
        case = self._open(case_id, version, "in_review", "failed")
        unknown = changes.keys() - set(FIELDS)
        if unknown or not changes:
            raise ValueError(f"cannot change: {sorted(unknown)}" if unknown else "nothing to change")
        if any(isinstance(v, list | dict) for f, v in changes.items() if f != "lines"):
            raise ValueError("a field takes one value")
        lines = changes.get("lines", [])
        if not isinstance(lines, list) or not all(isinstance(x, dict) for x in lines):
            raise ValueError("lines must be a list of objects")
        before = json.loads(case["invoice"] or "{}")
        after = parse.dump(parse.invoice(before | changes))
        for name, value in changes.items():
            if value not in (None, "", []) and after[name] in (None, []):
                raise ValueError(f"{name.replace('_', ' ')} is not readable: {value!r}")
        for n, line in enumerate(after["lines"], 1):
            if "lines" in changes and None in (line["quantity"], line["unit_price"], line["amount"]):
                raise ValueError(f"line {n} needs a quantity, unit price and amount")
        doubts = [d for d in json.loads(case["doubts"]) if not _covers(changes, d)]
        changed = {
            f: [_mask(f, before.get(f)), _mask(f, after[f])] for f in changes if before.get(f) != after[f]
        }
        case |= {
            "invoice": json.dumps(after),
            "doubts": json.dumps(doubts),
            "route": case["route"] or "typed",
        }
        _, seen = self.look(case)
        with self.store.write() as conn:
            self.store.save_decision(
                conn, case_id, seen.decision, "rules", seen.settled, "after a correction"
            )
            conn.executemany(
                "INSERT INTO corrections (case_id, user, field, at) VALUES (?, ?, ?, ?)",
                [(case_id, user.name, f, self.store.clock()) for f in changed],
            )
            detail = {"changed": changed, "reason": reason, "codes": sorted(seen.decision.codes)}
            keep = {k: case[k] for k in ("invoice", "doubts", "route")}
            self.store.move(conn, case, "in_review", user.name, "corrected", detail, **keep)

    def approve(self, case_id: int, version: int, reason: str, user: User) -> None:
        case = self._open(case_id, version, "in_review")
        shown = {f["message"] for f in self.store.latest_decision(case_id)["findings"]}
        while True:
            mark, seen = self.look(case)  # the ERP may have changed since the case was queued
            new = [f for f in seen.decision.findings if f.message not in shown]
            if new:
                codes = sorted({f.code for f in new})
                with self.store.write() as conn:
                    self.store.save_decision(
                        conn, case_id, seen.decision, "rules", seen.settled, "checked again"
                    )
                    self.store.move(conn, case, "in_review", "rules", "checked_again", {"new_codes": codes})
                raise Conflict(f"new problems were found: {', '.join(codes)}")
            blocked = blockers(seen)
            if blocked:
                raise CannotApprove("; ".join(blocked))
            refused = self.refusals(case_id, seen, user)
            if refused:
                raise NotAllowed("; ".join(refused))
            with self.store.write() as conn:
                if self.store.outbox_mark(conn) != mark:
                    continue
                decision = replace(seen.decision, outcome="approve")
                self.store.save_decision(conn, case_id, decision, user.name, seen.settled, reason)
                self._queue(conn, case, seen)
                detail = {"overrode": sorted(seen.decision.codes), "reason": reason}
                self.store.move(conn, case, "approved", user.name, "approved", detail)
                return

    def refusals(self, case_id: int, seen: Assessment, user: User) -> list[str]:
        """Why this person may not approve, though someone else could."""
        out = []
        manager = sorted(seen.decision.codes & NEEDS_MANAGER)
        if manager and user.role != "manager":
            out.append(f"a manager must approve: {', '.join(manager)}")
        fields = self.store.rows(
            "SELECT DISTINCT field FROM corrections WHERE case_id = ? AND user = ?", case_id, user.name
        )
        mine = sorted({f["field"] for f in fields} & SENSITIVE)
        if mine:
            names = ", ".join(m.replace("_", " ") for m in mine)
            out.append(f"you corrected {names}, so someone else must approve")
        return out

    def review(self, case: dict, user: User) -> dict:
        """All that a person needs to settle a case: the ERP's side of it, where values are printed, what each
        reader saw, and whether this person can approve."""
        invoice = parse.invoice(json.loads(case["invoice"] or "{}"))
        pages = sheets(self.page_folder(case))
        readings = self.store.rows(
            "SELECT model, data FROM extractions WHERE case_id = ? ORDER BY id", case["id"]
        )
        out = {
            "pages": [{"width": p["width"], "height": p["height"]} for p in pages],
            "places": places(pages, invoice),
            "readings": [json.loads(r["data"]) | {"model": r["model"]} for r in readings],
            "erp": None,
            "erp_down": False,
            "cannot_approve": [],
        }
        if case["state"] != "in_review":
            return out
        try:
            _, seen = self.look(case, trace=False)  # opening a page writes nothing
        except ErpError:
            return out | {"erp_down": True, "cannot_approve": ["the ERP cannot be reached"]}
        order, pairs = seen.match.order, seen.match.pairs
        out["cannot_approve"] = blockers(seen) + self.refusals(case["id"], seen, user)
        out["erp"] = {
            "vendors": [
                {"id": v.id, "name": v.name, "bank_account": v.bank_account, "status": v.status}
                for v in seen.match.vendors
            ],
            "order": order and {"number": order.number, "currency": order.currency, "status": order.status},
            "lines": [
                o and {k: str(getattr(o, k)) for k in ("description", "unit_price", "received", "billed")}
                for _, o in pairs
            ],
        }
        return out

    def reject(self, case_id: int, version: int, reason: str, user: User) -> None:
        case = self._open(case_id, version, "in_review", "failed")
        with self.store.write() as conn:
            self.store.move(conn, case, "rejected", user.name, "rejected", {"reason": reason})

    def retry_posting(self, case_id: int, version: int, user: User) -> None:
        """Sends the same saved request again, under the same key."""
        case = self._open(case_id, version, "post_failed")
        with self.store.write() as conn:
            conn.execute(
                "UPDATE outbox SET status = 'pending', attempts = 0, next_attempt = 0, lease_until = 0"
                " WHERE case_id = ? AND status = 'failed'",
                (case_id,),
            )
            self.store.move(conn, case, "approved", user.name, "retried_posting")


def blockers(seen: Assessment) -> list[str]:
    """Reasons an approval could not be posted, whoever gives it."""
    invoice, match, out = seen.invoice, seen.match, []
    if match.vendor is None:
        out.append("no single vendor record fits")
    if match.order is None:
        out.append("no purchase order was found")
    for name in ("invoice_number", "invoice_date", "total", "lines"):
        if not getattr(invoice, name):
            out.append(f"{name.replace('_', ' ')} is missing")
    if any(x.quantity is None for x in invoice.lines):
        out.append("a line has no quantity")
    number = norm_invoice_number(invoice.invoice_number)
    if any(number == norm_invoice_number(p.invoice_number) for p in match.posted):
        out.append("this invoice number is already posted for this vendor")
    return out


def _covers(changes: dict, doubt: str) -> bool:
    doubt = doubt.removeprefix(TOLD)
    if doubt.startswith("line ") or doubt == "number of lines":
        return "lines" in changes
    return doubt.replace(" ", "_") in changes


def _mask(field: str, value):
    """Bank accounts keep their last four characters in the audit log."""
    return f"...{norm_id(value)[-4:]}" if field == "bank_account" and value else value
