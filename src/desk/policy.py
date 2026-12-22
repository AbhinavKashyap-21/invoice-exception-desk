"""Decides whether an invoice can be approved without a person. Plain code: no model takes part."""

from dataclasses import dataclass
from decimal import Decimal

from desk.domain import TOLD, Decision, Finding, Invoice, norm_id, norm_invoice_number
from desk.matching import Match

SEVERITY = {
    "MISSING_FIELD": "medium",
    "LOW_CONFIDENCE": "medium",
    "VALUE_IN_NOTE": "critical",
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
    "APPROVAL_OFF": "low",
}


@dataclass(frozen=True)
class Policy:
    version: str = "2026-12-23.1"
    price_tolerance: Decimal = Decimal("0.02")
    rounding: Decimal = Decimal("0.02")
    auto_limit: Decimal = Decimal("10000")
    auto_up_to: Decimal | None = None  # for a rollout: people approve above this, and 0 means everything
    needs_bank_account: bool = True  # turn off for a customer whose vendors do not print one


def decide(invoice: Invoice, match: Match, policy: Policy | None = None) -> Decision:
    """Runs every rule, so the clerk sees all the problems at once."""
    policy = policy or Policy()
    found: list[Finding] = []

    def flag(code: str, message: str, where: str = "") -> None:
        found.append(Finding(code, SEVERITY[code], message, where))

    _document(invoice, policy, flag)
    _vendor(invoice, match, flag)
    _order(invoice, match, flag)
    _lines(match, policy, flag)
    if invoice.total is not None and invoice.total > policy.auto_limit:
        flag(
            "OVER_LIMIT",
            f"Total {invoice.total} is above the automatic limit of {policy.auto_limit}.",
            "total",
        )
    if policy.auto_up_to is not None and (invoice.total is None or invoice.total > policy.auto_up_to):
        flag("APPROVAL_OFF", f"Automatic approval is on only up to {policy.auto_up_to}.")
    return Decision("review" if found else "approve", tuple(found), policy.version)


def _document(invoice: Invoice, policy: Policy, flag) -> None:
    for name in ("invoice_number", "invoice_date", "currency", "total", "lines"):
        if not getattr(invoice, name) and getattr(invoice, name) != 0:
            flag("MISSING_FIELD", f"The invoice shows no {name.replace('_', ' ')}.", name)
    if not invoice.vendor_tax_id:  # the vendor may still be found by name, but a name alone is not enough
        flag("MISSING_FIELD", "The invoice shows no vendor tax ID.", "vendor_tax_id")
    if policy.needs_bank_account and not invoice.bank_account:
        flag("MISSING_FIELD", "No bank account was read, so it could not be checked.", "bank_account")
    unsure = [d for d in invoice.doubts if not d.startswith(TOLD)]
    if unsure:
        flag("LOW_CONFIDENCE", f"Check these against the page: {', '.join(unsure)}.")
    for doubt in invoice.doubts:
        if doubt.startswith(TOLD):
            name = doubt.removeprefix(TOLD)
            where = "" if name.startswith("line ") else name.replace(" ", "_")
            flag("VALUE_IN_NOTE", f"The page gives more than one {name}, or gives it in a note.", where)

    def off(a: Decimal, b: Decimal) -> bool:
        return abs(a - b) > policy.rounding

    for n, line in enumerate(invoice.lines, 1):
        if None in (line.quantity, line.unit_price, line.amount):
            flag("MISSING_FIELD", f"Line {n} lacks a quantity, price or amount.", f"lines.{n - 1}")
        elif off(line.quantity * line.unit_price, line.amount):
            flag(
                "ARITHMETIC_ERROR",
                f"Line {n}: {line.quantity} x {line.unit_price} is not {line.amount}.",
                f"lines.{n - 1}.amount",
            )
    amounts = [line.amount for line in invoice.lines]
    lines_total = sum(amounts, Decimal(0)) if amounts and None not in amounts else None
    # With no subtotal printed, the lines stand in for it; a missing tax counts as zero.
    base = invoice.subtotal if invoice.subtotal is not None else lines_total
    if lines_total is not None and off(lines_total, base):
        flag("ARITHMETIC_ERROR", f"The lines add up to {lines_total}, not {base}.", "subtotal")
    if base is not None and invoice.total is not None and off(base + (invoice.tax or 0), invoice.total):
        flag("ARITHMETIC_ERROR", f"{base} plus tax {invoice.tax or 0} is not {invoice.total}.", "total")


def _vendor(invoice: Invoice, match: Match, flag) -> None:
    if not match.vendors:
        flag(
            "VENDOR_NOT_FOUND",
            f"No vendor record for {invoice.vendor_name} ({invoice.vendor_tax_id}).",
            "vendor_tax_id",
        )
        return
    vendor = match.vendor
    if vendor is None:
        ids = ", ".join(v.id for v in match.vendors)
        flag("VENDOR_AMBIGUOUS", f"More than one vendor record fits: {ids}.", "vendor_tax_id")
        return
    if vendor.status == "blocked":
        flag("VENDOR_BLOCKED", f"{vendor.name} is blocked in the ERP.", "vendor_name")
    if invoice.bank_account and norm_id(invoice.bank_account) != norm_id(vendor.bank_account):
        flag(
            "BANK_CHANGED",
            "The bank account differs from the vendor record. Call the vendor on a known number.",
            "bank_account",
        )
    number = norm_invoice_number(invoice.invoice_number)
    for old in match.posted:
        same_number = number and number == norm_invoice_number(old.invoice_number)
        if same_number or (invoice.total, invoice.invoice_date) == (old.total, old.invoice_date):
            flag(
                "DUPLICATE_INVOICE",
                f"Already posted as {old.invoice_number}, {old.invoice_date}, {old.total}.",
                "invoice_number",
            )
            break


def _order(invoice: Invoice, match: Match, flag) -> None:
    if not invoice.po_number:
        flag("PO_MISSING", "The invoice shows no purchase order.", "po_number")
        return
    order = match.order
    if order is None:
        flag("PO_NOT_FOUND", f"The ERP has no purchase order {invoice.po_number}.", "po_number")
        return
    if order.status == "closed":
        flag("PO_CLOSED", f"Purchase order {order.number} is closed.", "po_number")
    if match.vendors and order.vendor_id not in {v.id for v in match.vendors}:
        flag("PO_VENDOR_MISMATCH", f"Purchase order {order.number} belongs to another vendor.", "po_number")
    if invoice.currency and invoice.currency != order.currency:
        flag("CURRENCY_MISMATCH", f"Invoice in {invoice.currency}, order in {order.currency}.", "currency")


def _lines(match: Match, policy: Policy, flag) -> None:
    for n, (line, ordered) in enumerate(match.pairs):
        if ordered is None:
            flag("LINE_NOT_ON_PO", f"'{line.description}' is not on the purchase order.", f"lines.{n}")
            continue
        limit = ordered.unit_price * (1 + policy.price_tolerance)
        if line.unit_price is not None and line.unit_price > limit:
            flag(
                "PRICE_VARIANCE",
                f"'{line.description}': {line.unit_price}, ordered at {ordered.unit_price}.",
                f"lines.{n}.unit_price",
            )
        if line.quantity is not None and ordered.billed + line.quantity > ordered.received:
            flag(
                "QTY_OVER_RECEIVED",
                f"'{line.description}': billing {line.quantity} after {ordered.billed}, "
                f"but {ordered.received} received.",
                f"lines.{n}.quantity",
            )
