from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from desk import parse
from desk.domain import Line, OrderLine, norm_invoice_number, norm_name
from desk.erp.client import ErpClient
from desk.erp.server import create_app
from desk.matching import find_match, pair_lines
from desk.policy import SEVERITY, Policy, decide
from desk.settings import make_policy
from desk.synth.__main__ import merge_erp
from desk.synth.scenarios import EXPECTED, build_split

D = Decimal


@pytest.mark.parametrize("split", ["dev", "heldout", "stress"])
def test_perfect_fields_give_exactly_the_expected_codes(split):
    cases = build_split(split)
    erp = ErpClient(TestClient(create_app(merge_erp(cases))))
    wrong = []
    for case in cases:
        invoice = parse.invoice(case.invoice)
        decision = decide(invoice, find_match(invoice, erp))
        if decision.codes != set(case.expected) or (decision.outcome == "approve") != (not case.expected):
            wrong.append((case.id, case.scenario, decision.codes))
    assert not wrong


def test_every_code_but_low_confidence_has_a_scenario():
    assert set().union(*EXPECTED.values()) == SEVERITY.keys() - {
        "LOW_CONFIDENCE",
        "VALUE_IN_NOTE",
        "APPROVAL_OFF",
    }


def test_the_two_sets_share_no_vendor_or_invoice():
    dev, held = build_split("dev"), build_split("heldout")
    for key in ("vendor_name", "vendor_tax_id", "invoice_number"):
        assert not {c.invoice[key] for c in dev} & {c.invoice[key] for c in held} - {None}


def test_every_layout_appears_digital_and_scanned():
    for split, layouts in (("dev", 3), ("heldout", 4)):
        groups = {(c.layout, c.route, not c.expected) for c in build_split(split)}
        assert len(groups) == layouts * 4


def clean():
    case = build_split("dev")[0]
    erp = ErpClient(TestClient(create_app(merge_erp([case]))))
    invoice = parse.invoice(case.invoice)
    return invoice, find_match(invoice, erp)


def test_doubt_stops_approval():
    invoice, match = clean()
    assert decide(invoice, match).outcome == "approve"
    assert decide(replace(invoice, doubts=["total"]), match).codes == {"LOW_CONFIDENCE"}


@pytest.mark.parametrize("change,flagged", [("0.02", False), ("0.0201", True)])
def test_price_tolerance_edge(change, flagged):
    invoice, match = clean()
    line, ordered = match.pairs[0]
    line.unit_price = ordered.unit_price * (1 + D(change))
    assert ("PRICE_VARIANCE" in decide(invoice, match).codes) is flagged


def test_limit_edge():
    invoice, match = clean()
    at = Policy(auto_limit=invoice.total)
    below = Policy(auto_limit=invoice.total - D("0.01"))
    assert "OVER_LIMIT" not in decide(invoice, match, at).codes
    assert "OVER_LIMIT" in decide(invoice, match, below).codes


def test_automatic_approval_can_be_limited_or_turned_off():
    invoice, match = clean()
    for limit, codes in (
        (invoice.total, set()),
        (invoice.total - 1, {"APPROVAL_OFF"}),
        (0, {"APPROVAL_OFF"}),
    ):
        assert decide(invoice, match, Policy(auto_up_to=D(limit))).codes == codes


def test_the_limit_comes_from_the_environment(monkeypatch):
    assert make_policy() == Policy()
    monkeypatch.setenv("DESK_AUTO_UP_TO", "0")
    assert make_policy().auto_up_to == 0
    monkeypatch.setenv("DESK_AUTO_UP_TO", "off")
    with pytest.raises(ArithmeticError):
        make_policy()


def test_an_empty_invoice_is_reviewed_not_crashed():
    invoice = parse.invoice({})
    erp = ErpClient(TestClient(create_app({"vendors": [], "orders": [], "posted": []})))
    assert decide(invoice, find_match(invoice, erp)).outcome == "review"


def order_line(n, sku, description):
    return OrderLine(n, sku, description, D(1), D(1), D(1), D(0))


def test_an_order_line_is_used_once_and_a_foreign_sku_is_not_matched_by_name():
    order = (order_line(1, "A1", "Hex bolt M8"),)
    twice = [Line("Hex bolt M8", D(1), D(1), D(1)), Line("Hex bolt M8", D(1), D(1), D(1))]
    assert [o is not None for _, o in pair_lines(twice, order)] == [True, False]
    assert pair_lines([Line("Hex bolt M8", D(1), D(1), D(1), "Z9")], order)[0][1] is None


def test_normalising():
    assert norm_invoice_number("INV-00123") == norm_invoice_number("inv 123")
    assert norm_invoice_number("INV-123") != norm_invoice_number("INV-1230")
    assert norm_name("Northwind Tools, L.L.C.") == norm_name("NORTHWIND TOOLS")


def test_parsing_refuses_to_guess():
    assert parse.number("$1,234.50") == D("1234.50")
    assert parse.number("1.234,50") is None
    assert parse.number("12,34") is None
    assert parse.day("03/11/2026") == date(2026, 3, 11)
    assert parse.day("soon") is None


def test_a_vendor_found_by_name_alone_goes_to_a_person():
    invoice, _ = clean()
    invoice.vendor_tax_id = None
    erp = ErpClient(TestClient(create_app(merge_erp([build_split("dev")[0]]))))
    match = find_match(invoice, erp)
    assert match.vendor and decide(invoice, match).codes == {"MISSING_FIELD"}


def test_a_saved_invoice_reads_back_the_same():
    invoice, _ = clean()
    assert parse.invoice(parse.dump(invoice)) == invoice
