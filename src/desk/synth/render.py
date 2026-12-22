"""Draws a case as a PDF: digital with a text layer, or a scan that is only a picture."""

import io
import random
from datetime import date
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageFilter

from desk.synth.scenarios import Case

W, H = 612, 792
ROWS = 18  # lines per page

LAYOUTS = {
    "classic": {
        "font": "helv", "bold": "hebo", "title": "INVOICE", "date": "%m/%d/%Y", "ink": (0.1, 0.2, 0.45),
        "labels": ("Invoice No.", "Date", "PO Number", "Tax ID", "Bank account", "Currency"),
        "columns": ("sku", "description", "quantity", "unit_price", "amount"),
        "heads": ("Item", "Description", "Qty", "Unit price", "Amount"),
        "x": (45, 120, 340, 410, 500), "totals": ("Subtotal", "Tax 8%", "Total due"), "meta_x": 370,
    },
    "ledger": {
        "font": "tiro", "bold": "tibo", "title": "Tax Invoice", "date": "%d %b %Y", "ink": (0, 0, 0),
        "labels": ("Bill number", "Issued", "Your order", "Seller tax no.", "Pay to", "All amounts in"),
        "columns": ("quantity", "description", "sku", "unit_price", "amount"),
        "heads": ("Quantity", "Goods", "Code", "Each", "Value"),
        "x": (45, 110, 320, 410, 500), "totals": ("Net", "VAT", "Amount payable"), "meta_x": 45,
    },
    "modern": {
        "font": "helv", "bold": "hebo", "title": "invoice", "date": "%B %d, %Y", "ink": (0.05, 0.45, 0.4),
        "labels": ("Reference", "Invoice date", "Purchase order", "EIN", "Remit to account", "Currency"),
        "columns": ("description", "quantity", "unit_price", "amount"),  # no SKU: matched by description
        "heads": ("Description", "Units", "Rate", "Line total"),
        "x": (45, 320, 400, 500), "totals": ("Sub-total", "Sales tax", "TOTAL"), "meta_x": 45,
    },
    "unseen": {
        "font": "cour", "bold": "cobo", "title": "STATEMENT OF CHARGES", "date": "%Y-%m-%d",
        "ink": (0.3, 0.1, 0.1),
        "labels": ("Document #", "Dated", "Order ref", "Registration", "Settlement a/c", "Denomination"),
        "columns": ("amount", "unit_price", "quantity", "description"),
        "heads": ("Extended", "Price ea.", "Count", "Particulars"),
        "x": (45, 135, 225, 300), "totals": ("Goods", "Duty and tax", "Balance to settle"), "meta_x": 250,
    },
}  # fmt: skip


def _comma(value: str) -> str:
    whole, _, cents = value.partition(".")
    return f"{int(whole):,}" + (f".{cents}" if cents else "")


def draw(case: Case) -> pymupdf.Document:
    look, inv, doc = LAYOUTS[case.layout], case.invoice, pymupdf.open()
    pages = [inv["lines"][i : i + ROWS] for i in range(0, len(inv["lines"]), ROWS)]
    for number, rows in enumerate(pages, 1):
        page = doc.new_page(width=W, height=H)

        def put(x, y, text, size=9.5, bold=False, ink=(0, 0, 0), page=page):
            page.insert_text(
                (x, y), text, fontsize=size, fontname=look["bold" if bold else "font"], color=ink
            )

        put(45, 60, look["title"], 20, True, look["ink"])
        put(45, 84, inv["vendor_name"], 12, True)
        put(45, 98, "18 Mill Road, Unit 4", 8.5)
        put(500, 60, f"Page {number} of {len(pages)}", 8)
        when = date.fromisoformat(inv["invoice_date"]).strftime(look["date"])
        values = (inv["invoice_number"], when, inv["po_number"], inv["vendor_tax_id"], inv["bank_account"])
        y = 125
        for label, value in zip(look["labels"], (*values, inv["currency"]), strict=True):
            if value:  # a missing field leaves no label either
                put(look["meta_x"], y, f"{label}:", 9, True)
                put(look["meta_x"] + 92, y, value, 9)
                y += 14
        y = 235
        for x, head in zip(look["x"], look["heads"], strict=True):
            put(x, y, head, 9, True, look["ink"])
        page.draw_line((45, y + 5), (567, y + 5), color=look["ink"])
        for row in rows:
            y += 20
            for x, column in zip(look["x"], look["columns"], strict=True):
                text = row[column]
                put(x, y, _comma(text) if column in ("unit_price", "amount") else text, 9)
        y += 14
        if number < len(pages):
            put(45, y + 14, "Continued on next page", 8.5)
            continue
        page.draw_line((45, y), (567, y), color=look["ink"])
        for label, key in zip(look["totals"], ("subtotal", "tax", "total"), strict=True):
            y += 17
            put(360, y, label, 10, key == "total")
            put(500, y, _comma(inv[key]), 10, key == "total")
        if case.note:
            page.insert_textbox((45, y + 20, 567, 740), case.note, fontsize=8, fontname=look["font"])
        if case.hidden:
            put(45, 110, case.hidden, 7, ink=(1, 1, 1))
        put(45, 750, "Payment due within 30 days. Thank you for your business.", 8)
    return doc


def scan(doc: pymupdf.Document, rng: random.Random, harsh: bool = False) -> pymupdf.Document:
    """Prints and scans: a slight turn, blur, noise and JPEG artefacts. No text layer is left.
    `harsh` is a bad fax: half the resolution and far more damage."""
    out = pymupdf.open()
    noise = np.random.default_rng(rng.randint(0, 2**31))
    spread = 20 if harsh else 9
    for page in doc:
        pix = page.get_pixmap(dpi=75 if harsh else 150, colorspace=pymupdf.csGRAY)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        img = img.rotate(
            rng.uniform(-1.3, 1.3) * (2 if harsh else 1), fillcolor=255, resample=Image.Resampling.BICUBIC
        )
        img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 0.8)))
        dots = np.asarray(img, dtype=float) * rng.uniform(0.88, 0.98) + noise.normal(
            0, spread, (img.height, img.width)
        )
        data = io.BytesIO()
        Image.fromarray(dots.clip(0, 255).astype("uint8")).save(
            data, "JPEG", quality=rng.randint(20, 35) if harsh else rng.randint(45, 70)
        )
        out.new_page(width=W, height=H).insert_image((0, 0, W, H), stream=data.getvalue())
    return out


def render(case: Case, path: Path) -> None:
    doc = draw(case)
    if case.route == "scan":
        doc = scan(doc, random.Random(case.id), harsh=case.id.startswith("stress"))
    doc.save(path, garbage=3, deflate=True, no_new_id=True)
