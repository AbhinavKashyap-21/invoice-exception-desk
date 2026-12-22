"""Turns printed strings into typed values. One place, so a reading choice is never hidden in a model."""

import re
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from desk.domain import Invoice, Line

DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%d %b %Y", "%d %B %Y", "%B %d, %Y", "%b %d, %Y")
CURRENCY = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP"}


def text(value) -> str | None:
    value = " ".join(str(value).split()) if value is not None else ""
    return None if value.lower() in ("", "null", "none", "n/a") else value


def number(value) -> Decimal | None:
    """`1,234.50` and `$1,234.50`. Anything else unclear, such as `1.234,50`, is None rather than a guess."""
    cleaned = re.sub(r"[$€£\s]|USD|EUR|GBP", "", text(value) or "")
    if not re.fullmatch(r"-?(\d+|\d{1,3}(,\d{3})+)(\.\d+)?", cleaned):
        return None
    try:
        return Decimal(cleaned.replace(",", ""))
    except InvalidOperation:
        return None


def day(value) -> date | None:
    """Slashed dates are read as month first, as in US invoices; the customer's setting would decide this."""
    for form in DATE_FORMATS:
        try:
            return datetime.strptime(text(value) or "", form).date()
        except ValueError:
            continue
    return None


def currency(value) -> str | None:
    code = (text(value) or "").upper()
    code = CURRENCY.get(code, code)
    return code if re.fullmatch(r"[A-Z]{3}", code) else None


def invoice(raw: dict) -> Invoice:
    names = ("invoice_number", "vendor_name", "vendor_tax_id", "po_number", "bank_account")
    lines = [
        Line(
            text(x.get("description")) or "",
            number(x.get("quantity")),
            number(x.get("unit_price")),
            number(x.get("amount")),
            text(x.get("sku")),
        )
        for x in raw.get("lines") or []
    ]
    return Invoice(
        **{n: text(raw.get(n)) for n in names},
        invoice_date=day(raw.get("invoice_date")),
        currency=currency(raw.get("currency")),
        subtotal=number(raw.get("subtotal")),
        tax=number(raw.get("tax")),
        total=number(raw.get("total")),
        lines=lines,
    )


def dump(value: Invoice) -> dict:
    """The invoice as JSON-ready strings. `invoice` reads it back unchanged, apart from the doubts."""

    def plain(v):
        if isinstance(v, list):
            return [plain(x) for x in v]
        if isinstance(v, dict):
            return {k: plain(x) for k, x in v.items()}
        if isinstance(v, Decimal):
            return format(v, "f")
        return v.isoformat() if isinstance(v, date) else v

    data = plain(asdict(value))
    del data["doubts"]
    return data
