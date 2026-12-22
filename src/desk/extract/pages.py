"""Page images for the review screen, and where each value is printed.

The worker makes the images and saves the words of each page. The API only serves those files, so a hostile
PDF is never opened by the process that answers people. A scan has no words, so it
gets images without positions.
"""

import json
import os
import shutil
import uuid
from pathlib import Path

import pymupdf

from desk import parse
from desk.domain import Invoice, norm_id

DPI = 150
MAX_SIDE = 2400  # pixels; a page may claim any size
LONGEST = 8  # words in one value
GAP = 8  # points between words that belong to different columns
MOST_BEFORE, MOST_AFTER = 4, 2  # words around a value, on its own run of text, before it counts as a sentence


def picture(page: pymupdf.Page) -> bytes:
    longest = max(page.rect.width, page.rect.height, 1) * DPI / 72
    dpi = DPI if longest <= MAX_SIDE else max(1, int(DPI * MAX_SIDE / longest))
    return page.get_pixmap(dpi=dpi).tobytes("jpeg", jpg_quality=85)


def prepare(pdf: Path, folder: Path, max_pages: int) -> None:
    """Fills `folder` once. It appears complete or not at all, whenever the worker is stopped."""
    if folder.exists():
        return
    part = folder.with_name(f"{folder.name}.{uuid.uuid4().hex}.part")
    part.mkdir(parents=True)
    try:
        sheets = []
        with pymupdf.open(pdf, filetype="pdf") as doc:
            for n, page in enumerate(doc.pages(0, min(len(doc), max_pages))):
                (part / f"{n}.jpg").write_bytes(picture(page))
                sheets.append(sheet(page))
        (part / "pages.json").write_text(json.dumps(sheets), encoding="utf-8")
        os.replace(part, folder)
    except OSError:
        if not folder.exists():  # otherwise another worker was first
            raise
    finally:
        shutil.rmtree(part, ignore_errors=True)


def sheets(folder: Path) -> list[dict]:
    path = folder / "pages.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def sheet(page: pymupdf.Page) -> dict:
    rows = [[(*w[:4], w[4]) for w in row] for row in rows_of(page)]
    return {"width": page.rect.width, "height": page.rect.height, "rows": rows}


def rows_of(page: pymupdf.Page) -> list[list[tuple]]:
    """Words grouped by printed row, left to right."""
    rows: list[tuple[float, list]] = []
    for word in sorted(page.get_text("words"), key=lambda w: (w[3], w[0])):
        if rows and abs(rows[-1][0] - word[3]) < 3:
            rows[-1][1].append(word)
        else:
            rows.append((word[3], [word]))
    return [sorted(words, key=lambda w: w[0]) for _, words in rows]


def in_sentence(row: list, start: int, end: int) -> bool:
    """Whether the words row[start:end] sit inside running text, rather than after a label or in a column."""
    first, last = start, end
    while first > 0 and row[first][0] - row[first - 1][2] <= GAP:
        first -= 1
    while last < len(row) and row[last][0] - row[last - 1][2] <= GAP:
        last += 1
    return start - first > MOST_BEFORE or last - end > MOST_AFTER


def has_unseen_text(page: pymupdf.Page) -> bool:
    """Text that a person would not see: invisible, transparent, white or tiny. White text on a dark band also
    counts; the page is then read as a picture, which costs a little and loses nothing."""
    for span in page.get_texttrace():
        color, inks = span["color"], span.get("colorspace")
        white = max(color) < 0.1 if inks == 4 else min(color) > 0.9
        if span["chars"] and (span["type"] == 3 or span["opacity"] < 0.1 or white or span["size"] < 4):
            return True
    return False


def places(pages: list[dict], invoice: Invoice, sentences: bool = True) -> dict[str, dict]:
    """Where values are printed, as fractions of the page: {"total": {"page": 0, "box": [x0, y0, x1, y1]}}.

    Without `sentences`, values printed inside running text are passed over.

    A value that is not found has no entry: the screen then shows no highlight rather than a wrong one.
    """
    rows = [(n, row) for n, page in enumerate(pages) for row in page["rows"]]
    found: dict[str, dict] = {}

    def mark(name: str, page: int, words: list) -> None:
        w, h = pages[page]["width"], pages[page]["height"]
        box = (min(x[0] for x in words) / w, min(x[1] for x in words) / h)
        box += (max(x[2] for x in words) / w, max(x[3] for x in words) / h)
        found[name] = {"page": page, "box": [round(v, 4) for v in box]}

    table_end = _lines(rows, invoice, mark)
    for name in ("invoice_number", "vendor_name", "vendor_tax_id", "po_number", "currency", "bank_account"):
        wanted = norm_id(getattr(invoice, name))
        hit = _first(rows, lambda text, w=wanted: norm_id(text) == w, sentences) if wanted else None
        if hit:
            mark(name, *hit)
    if invoice.invoice_date:
        hit = _first(rows, lambda text: parse.day(text) == invoice.invoice_date, sentences)
        if hit:
            mark("invoice_date", *hit)
    after = table_end  # the totals follow the table, in this order
    for name in ("subtotal", "tax", "total"):
        value = getattr(invoice, name)
        for i in range(after, len(rows)):
            row = rows[i][1]
            at = next(
                (k for k, w in enumerate(row) if value is not None and parse.number(w[4]) == value), None
            )
            if at is not None and (sentences or not in_sentence(row, at, at + 1)):
                mark(name, rows[i][0], [row[at]])
                after = i + 1
                break
    return found


def _first(rows, matches, sentences: bool) -> tuple[int, list] | None:
    for page, row in rows:
        for start in range(len(row)):
            for end in range(start + 1, min(len(row), start + LONGEST) + 1):
                if matches(" ".join(w[4] for w in row[start:end]).strip(" :")):
                    if sentences or not in_sentence(row, start, end):
                        return page, row[start:end]
    return None


def _lines(rows, invoice: Invoice, mark) -> int:
    """Marks each line on the first unused row that shows its quantity, price and amount."""
    at = 0
    for n, line in enumerate(invoice.lines):
        values = {k: getattr(line, k) for k in ("amount", "unit_price", "quantity")}
        for i in range(at, len(rows)):
            page, row = rows[i]
            free, hits = list(row), {}
            for name, value in values.items():
                word = next((w for w in free if value is not None and parse.number(w[4]) == value), None)
                if word is None:
                    break
                hits[name] = word
                free.remove(word)
            if len(hits) == len(values):
                for name, word in hits.items():
                    mark(f"lines.{n}.{name}", page, [word])
                mark(f"lines.{n}", page, row)
                at = i + 1
                break
    return at
