"""The types every part shares. Money and quantities are Decimal, never float."""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

TOLD = "told: "  # starts a doubt about a value that a note on the invoice gives, or that has a rival


@dataclass
class Line:
    description: str
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    sku: str | None = None


@dataclass
class Invoice:
    """An invoice as read from the page. None means the page does not show it, or it could not be read."""

    invoice_number: str | None = None
    vendor_name: str | None = None
    vendor_tax_id: str | None = None
    invoice_date: date | None = None
    po_number: str | None = None
    currency: str | None = None
    bank_account: str | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    lines: list[Line] = field(default_factory=list)
    doubts: list[str] = field(default_factory=list)  # critical fields with no support, or readers disagreed


@dataclass(frozen=True)
class Vendor:
    id: str
    name: str
    tax_id: str
    bank_account: str
    status: str = "active"  # active or blocked


@dataclass(frozen=True)
class OrderLine:
    line_no: int
    sku: str
    description: str
    unit_price: Decimal
    ordered: Decimal
    received: Decimal
    billed: Decimal


@dataclass(frozen=True)
class PurchaseOrder:
    number: str
    vendor_id: str
    currency: str
    status: str  # open or closed
    lines: tuple[OrderLine, ...]


@dataclass(frozen=True)
class PostedInvoice:
    vendor_id: str
    invoice_number: str
    invoice_date: date
    total: Decimal


@dataclass(frozen=True)
class Finding:
    """One problem with an invoice, in words a clerk can act on."""

    code: str
    severity: str
    message: str
    where: str = ""  # the value it is about, such as `total` or `lines.0.unit_price`


@dataclass(frozen=True)
class Decision:
    outcome: str  # approve or review
    findings: tuple[Finding, ...]
    policy_version: str

    @property
    def codes(self) -> set[str]:
        return {f.code for f in self.findings}


COMPANY_ENDINGS = {"llc", "inc", "ltd", "limited", "co", "corp", "gmbh", "company"}


def norm_id(value: str | None) -> str:
    """Letters and digits only, upper case: for tax IDs, PO numbers, SKUs and bank accounts."""
    return re.sub(r"[^A-Za-z0-9]", "", value or "").upper()


def norm_invoice_number(value: str | None) -> str:
    """`INV-00123` and `inv 123` are the same invoice, so leading zeros of each number go too."""
    parts = re.findall(r"[A-Z]+|\d+", (value or "").upper())
    return "-".join(p.lstrip("0") or "0" if p.isdigit() else p for p in parts)


def norm_name(value: str | None) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", (value or "").lower().replace(".", "")).split()
    while words and words[-1] in COMPANY_ENDINGS:
        words.pop()
    return " ".join(words)
