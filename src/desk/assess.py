"""From a reading to a decision: match, settle disputes with evidence, apply the policy."""

from dataclasses import dataclass, replace
from decimal import Decimal

from desk.domain import Decision, Invoice, norm_id
from desk.extract.reader import Reading
from desk.matching import Erp, Match, find_match
from desk.policy import Policy, decide

CENTS = Decimal("0.02")


@dataclass
class Assessment:
    invoice: Invoice
    match: Match
    decision: Decision
    settled: list[str]  # disputes that evidence resolved, kept for the audit log


def assess(reading: Reading, erp: Erp, policy: Policy | None = None) -> Assessment:
    invoice = reading.invoice
    match = find_match(invoice, erp)
    settled = settle(invoice, match) if reading.route == "scan" else []
    invoice = replace(invoice, doubts=[d for d in invoice.doubts if d not in settled])
    return Assessment(invoice, match, decide(invoice, match, policy), settled)


def settle(invoice: Invoice, match: Match) -> list[str]:
    """Disputed values that something other than a model confirms.

    A misread ID does not land by chance on the vendor that owns the order named on the same page, and misread
    amounts do not add up. Nothing confirms an invoice number or a date, so those always go to a person.
    """
    vendor, order = match.vendor, match.order
    linked = bool(vendor and order and order.vendor_id == vendor.id)
    sums = adds_up(invoice, match)
    settled = []
    for doubt in invoice.doubts:
        if doubt in ("vendor tax id", "po number"):
            confirmed = linked
        elif doubt == "bank account":
            confirmed = bool(
                linked
                and invoice.bank_account
                and norm_id(invoice.bank_account) == norm_id(vendor.bank_account)
            )
        elif doubt == "currency":
            confirmed = bool(linked and invoice.currency == order.currency)
        elif doubt in ("total", "number of lines") or doubt.startswith("line "):
            confirmed = linked and sums
        else:
            confirmed = False
        if confirmed:
            settled.append(doubt)
    return settled


def adds_up(invoice: Invoice, match: Match) -> bool:
    """Every line multiplies, the lines make the subtotal, subtotal and tax make the total, and every line is
    on the order. All of the figures must be printed: nothing is filled in."""
    lines = invoice.lines
    figures = [invoice.subtotal, invoice.tax, invoice.total]
    figures += [v for x in lines for v in (x.quantity, x.unit_price, x.amount)]
    if not lines or None in figures or any(ordered is None for _, ordered in match.pairs):
        return False
    return (
        all(abs(x.quantity * x.unit_price - x.amount) <= CENTS for x in lines)
        and abs(sum(x.amount for x in lines) - invoice.subtotal) <= CENTS
        and abs(invoice.subtotal + invoice.tax - invoice.total) <= CENTS
    )
