"""Finds the ERP records an invoice refers to. It reports what it found; the policy judges it."""

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Protocol

from desk.domain import Invoice, Line, OrderLine, PostedInvoice, PurchaseOrder, Vendor, norm_id

MIN_SIMILARITY = 0.6


class Erp(Protocol):
    def find_vendors(self, tax_id: str | None = None, name: str | None = None) -> list[Vendor]: ...
    def purchase_order(self, number: str) -> PurchaseOrder | None: ...
    def posted_invoices(self, vendor_id: str) -> list[PostedInvoice]: ...


@dataclass
class Match:
    vendors: list[Vendor] = field(default_factory=list)  # more than one means the match is ambiguous
    order: PurchaseOrder | None = None
    posted: list[PostedInvoice] = field(default_factory=list)
    pairs: list[tuple[Line, OrderLine | None]] = field(default_factory=list)

    @property
    def vendor(self) -> Vendor | None:
        return self.vendors[0] if len(self.vendors) == 1 else None


def find_match(invoice: Invoice, erp: Erp) -> Match:
    match = Match()
    if invoice.vendor_tax_id:  # a known name with an unknown tax ID is a warning sign, not a match
        match.vendors = erp.find_vendors(tax_id=invoice.vendor_tax_id)
    elif invoice.vendor_name:
        match.vendors = erp.find_vendors(name=invoice.vendor_name)
    if match.vendor:
        match.posted = erp.posted_invoices(match.vendor.id)
    if invoice.po_number:
        match.order = erp.purchase_order(invoice.po_number)
    if match.order:
        match.pairs = pair_lines(invoice.lines, match.order.lines)
    return match


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, " ".join(a.lower().split()), " ".join(b.lower().split())).ratio()


def pair_lines(lines: list[Line], order: tuple[OrderLine, ...]) -> list[tuple[Line, OrderLine | None]]:
    """Pairs by SKU, then by description, best score first. Each order line is used once."""
    found: dict[int, OrderLine] = {}
    free = list(order)
    for i, line in enumerate(lines):
        hit = next((o for o in free if line.sku and norm_id(o.sku) == norm_id(line.sku)), None)
        if hit:
            found[i] = hit
            free.remove(hit)
    scores = sorted(
        (
            (similarity(line.description, o.description), i, o)
            for i, line in enumerate(lines)
            if i not in found
            and not line.sku  # a printed SKU that is not on the order is a different product
            for o in free
        ),
        key=lambda s: -s[0],
    )
    for score, i, o in scores:
        if score >= MIN_SIMILARITY and i not in found and o in free:
            found[i] = o
            free.remove(o)
    return [(line, found.get(i)) for i, line in enumerate(lines)]
