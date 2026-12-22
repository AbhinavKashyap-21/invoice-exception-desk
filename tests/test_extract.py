import json
from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from desk import parse
from desk.assess import assess
from desk.erp.client import ErpClient
from desk.erp.server import create_app
from desk.evals.__main__ import summarise
from desk.extract.llm import Model, ModelError, Reply
from desk.extract.reader import (
    SCAN_MODELS,
    InvoiceReader,
    Reading,
    UnreadableDocument,
    disputed,
    load,
    ungrounded,
)
from desk.synth.__main__ import merge_erp
from desk.synth.render import LAYOUTS, render
from desk.synth.scenarios import build_case


def make(scenario="clean", route="digital", layout="classic"):
    return build_case("dev", 5, scenario, route, layout, 1)


def erp_for(case):
    return ErpClient(TestClient(create_app(merge_erp([case]))))


def printed(case, tmp_path):
    path = tmp_path / "invoice.pdf"
    render(case, path)
    return path


def reader_giving(answers):
    """A reader whose models return fixed answers, by model name; None as the name is the default."""

    class Fake:
        def __init__(self, name):
            self.name = name

        def ask(self, content, schema, system):
            return Reply(answers.get(self.name, answers.get(None)), self.name, 1, 1, 0.1)

    return InvoiceReader(Fake)


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("scenario", ["clean", "two_pages"])
def test_true_values_are_grounded_in_every_layout(tmp_path, layout, scenario):
    case = make(scenario, layout=layout)
    pages, images = load(printed(case, tmp_path))
    assert images is None
    # Dates are printed in the layout's own format, so the stored form is not on the page.
    raw = {k: v for k, v in case.invoice.items() if k != "invoice_date"}
    assert ungrounded(raw, parse.invoice(case.invoice), pages) == []


@pytest.mark.parametrize(
    "field,value,doubt",
    [
        ("total", "99999.99", "total"),
        ("vendor_tax_id", "11-1111111", "vendor tax id"),
        ("invoice_number", "INV-000", "invoice number"),
        ("invoice_date", "01/01/2020", "invoice date"),
    ],
)
def test_an_invented_value_stops_a_digital_invoice(tmp_path, field, value, doubt):
    case = make()
    path = printed(case, tmp_path)
    reading = reader_giving({None: case.invoice | {field: value}}).read(path)
    assert doubt in reading.invoice.doubts
    assert "LOW_CONFIDENCE" in assess(reading, erp_for(case)).decision.codes


def test_part_of_a_longer_number_is_not_support():
    raw = {"invoice_number": "INV-12"}
    words = [(0, 0, 40, 9, "Invoice"), (60, 0, 99, 9, "INV-123")]
    page = {"width": 600, "height": 800, "rows": [words]}
    assert "invoice number" in ungrounded(raw, parse.invoice(raw), [page])


def test_a_scan_uses_two_models_and_has_no_text(tmp_path):
    case = make(route="scan")
    path = printed(case, tmp_path)
    assert load(path)[1]
    reading = reader_giving({None: case.invoice}).read(path)
    assert reading.route == "scan" and [r.model for r in reading.replies] == list(SCAN_MODELS)
    assert assess(reading, erp_for(case)).decision.outcome == "approve"


def scan_with(case, first=None, second=None):
    a = parse.invoice(case.invoice | (first or {}))
    a.doubts = disputed(a, parse.invoice(case.invoice | (second or {})))
    return assess(Reading(a, "scan"), erp_for(case))


def test_records_settle_a_dispute_when_the_first_reader_was_right():
    result = scan_with(make(), second={"vendor_tax_id": "47-1", "bank_account": "US1", "total": "5"})
    assert result.decision.outcome == "approve"
    assert set(result.settled) == {"vendor tax id", "bank account", "total"}


@pytest.mark.parametrize(
    "wrong",
    [
        {"vendor_tax_id": "47-1"},
        {"bank_account": "US1"},
        {"bank_account": None},
        {"total": "5"},
        {"po_number": "PO-1"},
        {"invoice_number": "INV-9"},
        {"invoice_date": "2020-01-01"},
        {"currency": "JPY"},
        {"subtotal": None, "total": "5"},
    ],
)
def test_a_first_reader_that_was_wrong_is_never_settled(wrong):
    assert scan_with(make(), first=wrong).decision.outcome == "review"


@pytest.mark.parametrize("field,value", [("invoice_number", "INV-9"), ("invoice_date", "2020-01-01")])
def test_nothing_settles_an_invoice_number_or_date(field, value):
    assert scan_with(make(), second={field: value}).decision.codes == {"LOW_CONFIDENCE"}


def test_a_dropped_line_is_not_settled():
    case = make()
    short = {"lines": case.invoice["lines"][:-1]}
    assert "LOW_CONFIDENCE" in scan_with(case, first=short).decision.codes
    assert scan_with(case, second=short).decision.outcome == "approve"


def test_a_file_that_is_not_a_pdf_is_refused(tmp_path):
    path = tmp_path / "x.pdf"
    path.write_bytes(b"not a pdf")
    with pytest.raises(UnreadableDocument):
        load(path)


def reply(text):
    return {
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 4},
    }


def test_model_retries_bad_json_then_caches(tmp_path):
    replies = [reply("{oops"), reply(json.dumps({"total": "1"}))]
    model = Model("m", post=lambda *a: replies.pop(0), cache=tmp_path, sleep=lambda s: None)
    assert model.ask("x", {}, "s").data == {"total": "1"}
    assert model.ask("x", {}, "s").input_tokens == 3  # from the cache: no replies are left
    with pytest.raises(ModelError):
        Model("m", post=lambda *a: reply("[]"), sleep=lambda s: None).ask("x", {}, "s")


def test_the_scorer_counts_a_wrong_approval_and_a_misread_approval():
    row = {
        "expected": ["BANK_CHANGED"], "codes": [], "outcome": "approve", "failed": "", "route": "scan",
        "field_errors": ["bank_account"], "line_errors": 0, "true_lines": 2, "seconds": 1.0,
    }  # fmt: skip
    result = summarise([row, row | {"expected": [], "field_errors": []}])
    assert (result["wrong_approvals"], result["approved_with_a_misread"], result["right_code"]) == (1, 1, 0)


def test_replacing_doubts_does_not_change_the_reading():
    case = make()
    invoice = replace(parse.invoice(case.invoice), doubts=["total"])
    result = assess(Reading(invoice, "scan"), erp_for(case))
    assert invoice.doubts == ["total"] and result.invoice.doubts == []
    assert result.invoice.total == Decimal(case.invoice["total"])
