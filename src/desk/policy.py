"""Decides whether an invoice can be approved without a person. Plain code: no model takes part."""

from dataclasses import dataclass
from decimal import Decimal

from desk.domain import Decision, Finding, Invoice, norm_id, norm_invoice_number
from desk.matching import Match

SEVERITY = {
    "MISSING_FIELD": "medium",
    "LOW_CONFIDENCE": "medium",
    "ARITHMETIC_ERROR": "medium",
    "VENDOR_NOT_FOUND": "high",
    "VENDOR_AMBIGUOUS": "medium",
    "VENDOR_BLOCKED": "high",
    "BANK_CHANGED": "critical",
    "DUPLICATE_INVOICE": "critical",
    "PO_MISSING": "medium",
    "PO_NOT_FOUND": "high",
    "PO_CLOSED": "medium",
    "PO_VENDOR_MISMATCH": "high",
    "CURRENCY_MISMATCH": "high",
    "LINE_NOT_ON_PO": "medium",
    "PRICE_VARIANCE": "medium",
    "QTY_OVER_RECEIVED": "high",
    "OVER_LIMIT": "medium",
}


@dataclass(frozen=True)
class Policy:
    version: str = "2026-12-22.2"
    price_tolerance: Decimal = Decimal("0.02")
    rounding: Decimal = Decimal("0.02")
    auto_limit: Decimal = Decimal("10000")


def decide(invoice: Invoice, match: Match, policy: Policy | None = None) -> Decision:
    """Runs every rule, so the clerk sees all the problems at once."""
    policy = policy or Policy()
    found: list[Finding] = []

    def flag(code: str, message: str) -> None:
        found.append(Finding(code, SEVERITY[code], message))

    _document(invoice, policy, flag)
    _vendor(invoice, match, flag)
    _order(invoice, match, flag)
    _lines(match, policy, flag)
    if invoice.total is not None and invoice.total > policy.auto_limit:
        flag("OVER_LIMIT", f"Total {invoice.total} is above the automatic limit of {policy.auto_limit}.")
    return Decision("review" if found else "approve", tuple(found), policy.version)


def _document(invoice: Invoice, policy: Policy, flag) -> None:
    for name in ("invoice_number", "invoice_date", "currency", "total", "lines"):
        if not getattr(invoice, name) and getattr(invoice, name) != 0:
            flag("MISSING_FIELD", f"The invoice shows no {name.replace('_', ' ')}.")
    if not invoice.vendor_tax_id:  # the vendor may still be found by name, but a name alone is not enough
        flag("MISSING_FIELD", "The invoice shows no vendor tax ID.")
    if invoice.doubts:
        flag("LOW_CONFIDENCE", f"Check these against the page: {', '.join(invoice.doubts)}.")

    def off(a: Decimal, b: Decimal) -> bool:
        return abs(a - b) > policy.rounding

    for n, line in enumerate(invoice.lines, 1):
        if None in (line.quantity, line.unit_price, line.amount):
            flag("MISSING_FIELD", f"Line {n} lacks a quantity, price or amount.")
        elif off(line.quantity * line.unit_price, line.amount):
            flag("ARITHMETIC_ERROR", f"Line {n}: {line.quantity} x {line.unit_price} is not {line.amount}.")
    amounts = [line.amount for line in invoice.lines]
    lines_total = sum(amounts, Decimal(0)) if amounts and None not in amounts else None
    # With no subtotal printed, the lines stand in for it; a missing tax counts as zero.
    base = invoice.subtotal if invoice.subtotal is not None else lines_total
    if lines_total is not None and off(lines_total, base):
        flag("ARITHMETIC_ERROR", f"The lines add up to {lines_total}, not {base}.")
    if base is not None and invoice.total is not None and off(base + (invoice.tax or 0), invoice.total):
        flag("ARITHMETIC_ERROR", f"{base} plus tax {invoice.tax or 0} is not {invoice.total}.")


def _vendor(invoice: Invoice, match: Match, flag) -> None:
    if not match.vendors:
        flag("VENDOR_NOT_FOUND", f"No vendor record for {invoice.vendor_name} ({invoice.vendor_tax_id}).")
        return
    vendor = match.vendor
    if vendor is None:
        ids = ", ".join(v.id for v in match.vendors)
        flag("VENDOR_AMBIGUOUS", f"More than one vendor record fits: {ids}.")
        return
    if vendor.status == "blocked":
        flag("VENDOR_BLOCKED", f"{vendor.name} is blocked in the ERP.")
    if invoice.bank_account and norm_id(invoice.bank_account) != norm_id(vendor.bank_account):
        flag(
            "BANK_CHANGED",
            "The bank account differs from the vendor record. Call the vendor on a known number.",
        )
    number = norm_invoice_number(invoice.invoice_number)
    for old in match.posted:
        same_number = number and number == norm_invoice_number(old.invoice_number)
        if same_number or (invoice.total, invoice.invoice_date) == (old.total, old.invoice_date):
            flag(
                "DUPLICATE_INVOICE",
                f"Already posted as {old.invoice_number}, {old.invoice_date}, {old.total}.",
            )
            break


def _order(invoice: Invoice, match: Match, flag) -> None:
    if not invoice.po_number:
        flag("PO_MISSING", "The invoice shows no purchase order.")
        return
    order = match.order
    if order is None:
        flag("PO_NOT_FOUND", f"The ERP has no purchase order {invoice.po_number}.")
        return
    if order.status == "closed":
        flag("PO_CLOSED", f"Purchase order {order.number} is closed.")
    if match.vendors and order.vendor_id not in {v.id for v in match.vendors}:
        flag("PO_VENDOR_MISMATCH", f"Purchase order {order.number} belongs to another vendor.")
    if invoice.currency and invoice.currency != order.currency:
        flag("CURRENCY_MISMATCH", f"Invoice in {invoice.currency}, order in {order.currency}.")


def _lines(match: Match, policy: Policy, flag) -> None:
    for line, ordered in match.pairs:
        if ordered is None:
            flag("LINE_NOT_ON_PO", f"'{line.description}' is not on the purchase order.")
            continue
        limit = ordered.unit_price * (1 + policy.price_tolerance)
        if line.unit_price is not None and line.unit_price > limit:
            flag(
                "PRICE_VARIANCE", f"'{line.description}': {line.unit_price}, ordered at {ordered.unit_price}."
            )
        if line.quantity is not None and ordered.billed + line.quantity > ordered.received:
            flag(
                "QTY_OVER_RECEIVED",
                f"'{line.description}': billing {line.quantity} after {ordered.billed}, "
                f"but {ordered.received} received.",
            )
