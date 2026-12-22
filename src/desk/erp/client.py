"""The ERP client. Retries what may pass, gives up on what will not, and never posts an invoice twice."""

import hashlib
import random
import time
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import httpx

from desk.domain import (
    Invoice,
    OrderLine,
    PostedInvoice,
    PurchaseOrder,
    Vendor,
    norm_invoice_number,
)
from desk.matching import Match

RETRY_STATUS = {429, 500, 502, 503, 504}


class ErpError(Exception):
    """The ERP refused the request, or stayed unavailable after every retry."""


def posting_key(vendor_id: str, invoice_number: str) -> str:
    """The same invoice always gives the same key, also after a restart."""
    return hashlib.sha256(f"{vendor_id}|{norm_invoice_number(invoice_number)}".encode()).hexdigest()


class ErpClient:
    def __init__(
        self,
        http: httpx.Client,
        attempts: int = 8,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.http, self.attempts, self.sleep = http, attempts, sleep

    def _send(self, method: str, path: str, **kwargs) -> httpx.Response:
        problem = ""
        for attempt in range(self.attempts):
            wait = random.uniform(0, min(20, 0.5 * 2**attempt))  # full jitter
            try:
                response = self.http.request(method, path, **kwargs)
            except httpx.TransportError as error:  # timeouts and dropped connections
                problem = type(error).__name__
            else:
                if response.status_code not in RETRY_STATUS:
                    return response
                problem = f"HTTP {response.status_code}"
                asked = response.headers.get("Retry-After", "")
                wait = max(wait, float(asked)) if asked.isdigit() else wait
            if attempt + 1 < self.attempts:
                self.sleep(wait)
        raise ErpError(f"{method} {path}: {problem} after {self.attempts} attempts")

    def _get(self, path: str, params: dict | None = None):
        response = self._send("GET", path, params=params)
        if response.status_code == 404:
            return None
        if response.is_error:
            raise ErpError(f"GET {path}: HTTP {response.status_code}")
        return response.json()

    def find_vendors(self, tax_id: str | None = None, name: str | None = None) -> list[Vendor]:
        params = {"tax_id": tax_id} if tax_id else {"name": name}
        return [Vendor(**v) for v in self._get("/vendors", params) or []]

    def purchase_order(self, number: str) -> PurchaseOrder | None:
        # The number was read from a page, so it must not be able to change the path.
        safe = "".join(c for c in number if c.isalnum() or c == "-")
        data = self._get(f"/purchase-orders/{safe}") if safe else None
        if data is None:
            return None
        numbers = ("unit_price", "ordered", "received", "billed")
        lines = tuple(OrderLine(**(x | {k: Decimal(x[k]) for k in numbers})) for x in data["lines"])
        return PurchaseOrder(**(data | {"lines": lines}))

    def posted_invoices(self, vendor_id: str) -> list[PostedInvoice]:
        return [
            PostedInvoice(
                p["vendor_id"],
                p["invoice_number"],
                date.fromisoformat(p["invoice_date"]),
                Decimal(p["total"]),
            )
            for p in self._get("/invoices", {"vendor_id": vendor_id}) or []
        ]

    def post_invoice(self, invoice: Invoice, match: Match) -> str:
        """Posts an approved invoice and returns the ERP's document number."""
        if not (match.vendor and match.order and invoice.invoice_number and invoice.invoice_date):
            raise ValueError("only a matched invoice can be posted")
        body = {
            "vendor_id": match.vendor.id,
            "invoice_number": invoice.invoice_number,
            "invoice_date": invoice.invoice_date.isoformat(),
            "total": str(invoice.total),
            "po_number": match.order.number,
            "lines": [{"line_no": o.line_no, "quantity": str(x.quantity)} for x, o in match.pairs if o],
        }
        key = posting_key(match.vendor.id, invoice.invoice_number)
        response = self._send("POST", "/invoices", json=body, headers={"Idempotency-Key": key})
        if response.is_error:
            raise ErpError(f"posting refused: HTTP {response.status_code} {response.text[:200]}")
        return response.json()["id"]
