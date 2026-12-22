from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from desk import parse
from desk.erp.client import ErpClient, ErpError
from desk.erp.server import Faults, create_app
from desk.matching import find_match
from desk.synth.__main__ import merge_erp
from desk.synth.scenarios import build_case

POSTINGS = 200


def setup(faults=None, count=POSTINGS):
    cases = [build_case("dev", i, "clean", "digital", "classic", 1) for i in range(count)]
    app = create_app(merge_erp(cases), faults)
    return app, [parse.invoice(c.invoice) for c in cases]


def test_200_postings_under_faults_lose_nothing_and_repeat_nothing():
    app, invoices = setup(Faults(rate_limit=0.1, unavailable=0.1, lost_reply=0.2, seed=3))
    erp = ErpClient(TestClient(app), attempts=15, sleep=lambda s: None)

    def post(invoice):
        return erp.post_invoice(invoice, find_match(invoice, erp))

    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(post, invoices))
    numbers = [p["invoice_number"] for p in app.state.posted]
    assert len(set(ids)) == POSTINGS
    assert sorted(numbers) == sorted(i.invoice_number for i in invoices)


def test_without_the_key_the_same_faults_do_repeat_postings():
    """Shows that the test above can fail."""
    app, invoices = setup(Faults(lost_reply=0.3, seed=3), 40)
    http = TestClient(app)
    for invoice in invoices:
        body = {"vendor_id": "V", "invoice_number": invoice.invoice_number, "invoice_date": "2026-01-01"}
        body |= {"total": "1", "po_number": "x", "lines": []}
        while http.post("/invoices", json=body).status_code != 201:
            pass
    assert len(app.state.posted) > 40


def test_a_timeout_after_the_invoice_was_saved_does_not_post_it_twice():
    app, [invoice] = setup(count=1)

    class DropsFirstReply(TestClient):
        dropped = False

        def request(self, method, url, **kwargs):
            response = super().request(method, url, **kwargs)
            if method == "POST" and not self.dropped:
                self.dropped = True
                raise httpx.ReadTimeout("no reply")
            return response

    http = DropsFirstReply(app)
    erp = ErpClient(http, sleep=lambda s: None)
    erp.post_invoice(invoice, find_match(invoice, erp))
    assert http.dropped and len(app.state.posted) == 1


def test_a_refused_request_is_not_retried_and_an_outage_ends():
    calls = []

    def answer(status):
        def handler(request):
            calls.append(request)
            return httpx.Response(status)

        http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://erp")
        return ErpClient(http, attempts=4, sleep=lambda s: None)

    with pytest.raises(ErpError):
        answer(400).posted_invoices("V1")
    assert len(calls) == 1
    calls.clear()
    with pytest.raises(ErpError):
        answer(503).posted_invoices("V1")
    assert len(calls) == 4


def test_retry_after_is_obeyed():
    replies, waits = [httpx.Response(429, headers={"Retry-After": "30"}), httpx.Response(200, json=[])], []
    http = httpx.Client(transport=httpx.MockTransport(lambda r: replies.pop(0)), base_url="http://erp")
    ErpClient(http, sleep=waits.append).posted_invoices("V1")
    assert waits == [30]


def test_a_po_number_read_from_a_page_cannot_change_the_path():
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(404)

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://erp")
    assert ErpClient(http).purchase_order("../invoices?vendor_id=V1") is None
    assert seen == ["/purchase-orders/invoicesvendoridV1"]


def test_the_circuit_breaker_stops_calling_then_tries_again():
    calls, now, status = [], [0.0], [503]

    def handler(request):
        calls.append(request)
        return httpx.Response(status[0], json=[])

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://erp")
    erp = ErpClient(http, attempts=2, sleep=lambda s: None, trip_after=2, clock=lambda: now[0])
    for _ in range(5):
        with pytest.raises(ErpError):
            erp.posted_invoices("V1")
    assert len(calls) == 4  # two requests of two attempts, then none
    now[0], status[0] = 61.0, 200
    assert erp.posted_invoices("V1") == [] and erp.posted_invoices("V1") == []
