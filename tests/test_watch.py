"""Traces, numbers and alerts."""

import json

import pytest
from fastapi.testclient import TestClient
from helpers import CLERK, Bench, make

from desk.api import create_app
from desk.domain import Decision
from desk.erp.client import ErpError
from desk.erp.server import Faults
from desk.extract import reader as reading
from desk.extract.llm import Model
from desk.policy import Policy
from desk.synth.render import render
from desk.synth.scenarios import build_case
from desk.trace import tracing
from desk.workflow.access import add_user
from desk.workflow.metrics import DAY, alerts, numbers


def test_a_case_leaves_a_trace_of_its_erp_calls(tmp_path):
    bench = Bench(tmp_path, [make()])
    case_id = bench.send(bench.cases[0])
    bench.drain()
    spans = bench.store.rows("SELECT * FROM spans ORDER BY id")
    assert [(s["step"], s["name"]) for s in spans][-1] == ("post", "POST /invoices")
    assert {s["step"] for s in spans} == {"check", "post"} and {s["case_id"] for s in spans} == {case_id}
    assert all(s["attempts"] == 1 and s["problem"] == "" for s in spans)


def test_a_failed_call_is_traced_without_its_text(tmp_path):
    bench = Bench(tmp_path, [make()], Faults(unavailable=1))
    case_id = bench.send(bench.cases[0])
    with pytest.raises(ErpError), tracing(bench.store, case_id, "check"):
        bench.erp.purchase_order("PO-SECRET")
    [span] = bench.store.rows("SELECT * FROM spans")
    assert (span["name"], span["attempts"], span["problem"]) == ("GET /purchase-orders", 2, "ErpError")
    assert "SECRET" not in json.dumps(span)


def test_both_readers_of_a_scan_are_traced_with_their_tokens(tmp_path):
    case = build_case("dev", 0, "clean", "scan", "classic", 1)
    render(case, tmp_path / "a.pdf")
    bench = Bench(tmp_path, [make()])
    case_id = bench.send(bench.cases[0])
    answer = {"choices": [{"message": {"content": json.dumps(case.invoice)}}]}
    answer["usage"] = {"prompt_tokens": 1000, "completion_tokens": 100}
    reader = reading.InvoiceReader(lambda name: Model(name, post=lambda *a: answer))
    with tracing(bench.store, case_id, "read"):
        reader.read(tmp_path / "a.pdf")
    spans = bench.store.rows("SELECT * FROM spans")
    assert {s["name"] for s in spans} == set(reading.SCAN_MODELS)
    prices = dict.fromkeys(reading.SCAN_MODELS, [1.0, 10.0])
    found = numbers(bench.store, prices=prices)
    assert found["model_cost_per_invoice"] == pytest.approx(0.004)
    assert numbers(bench.store)["model_cost"] is None
    assert numbers(bench.store)["models_without_a_price"] == sorted(reading.SCAN_MODELS)


def test_a_trace_that_cannot_be_saved_does_not_stop_the_case(tmp_path, monkeypatch):
    bench = Bench(tmp_path, [make()])
    monkeypatch.setattr(bench.store, "save_spans", lambda *a: 1 / 0)
    case_id = bench.send(bench.cases[0])
    bench.drain()
    assert bench.state(case_id) == "posted"


def test_the_numbers_count_what_happened(tmp_path):
    bench = Bench(tmp_path, [make(), make("price_high", 1), make("no_po", 2)])
    ids = [bench.send(c) for c in bench.cases]
    bench.drain()
    bench.desk.approve(ids[1], bench.version(ids[1]), "agreed by phone", CLERK)
    bench.desk.reject(ids[2], bench.version(ids[2]), "no order exists", CLERK)
    bench.drain()
    found = numbers(bench.store)
    assert (found["decided"], found["approved_by_rules"]) == (3, 0.3333)
    assert found["codes"] == {"PO_MISSING": 1, "PRICE_VARIANCE": 1}
    assert found["people"] == {"approved": 1, "rejected": 1}
    assert found["overridden_codes"] == {"PRICE_VARIANCE": 1}
    assert (found["postings"], found["posting_failures"]) == ({"posted": 2}, 0)
    assert found["oldest_open"] is None and alerts(bench.store) == []


def test_an_old_case_and_a_failed_posting_raise_alerts(tmp_path):
    bench = Bench(tmp_path, [make("price_high")])
    case_id = bench.send(bench.cases[0])
    bench.drain()
    bench.clock.now += 3.9 * 3600
    assert alerts(bench.store) == []
    bench.clock.now += 0.2 * 3600
    assert f"case {case_id} has been open for 4.1 hours" in alerts(bench.store)[0]
    with bench.store.write() as conn:
        bench.store.audit(conn, case_id, "worker", "posting_failed", {})
    assert "1 of 1 postings failed in the last day" in alerts(bench.store)


def test_a_sudden_change_in_what_the_rules_approve_raises_an_alert(tmp_path):
    bench = Bench(tmp_path, [make()])

    def decide(good, bad):
        with bench.store.write() as conn:
            for n in range(good + bad):
                sha = f"{bench.clock.now}-{good}-{n}"
                sql = (
                    "INSERT INTO cases (sha256, state, received_at, updated_at) VALUES (?, 'rejected', 0, 0)"
                )
                case_id = conn.execute(sql, (sha,)).lastrowid
                outcome = "approve" if n < good else "review"
                bench.store.save_decision(conn, case_id, Decision(outcome, [], "v"), "rules")

    decide(70, 30)
    bench.clock.now += 2 * DAY
    decide(20, 20)
    assert alerts(bench.store) == []  # too few to tell
    decide(10, 10)
    assert alerts(bench.store) == ["the rules approved 50% in the last day, against 70% in the week before"]


def test_the_api_serves_numbers_and_traces_to_people_who_may_look(tmp_path):
    bench = Bench(tmp_path, [make()])
    case_id = bench.send(bench.cases[0])
    bench.drain()
    http = TestClient(create_app(bench.desk))
    auth = {"Authorization": f"Bearer {add_user(bench.store, 'ada', 'auditor')}"}
    assert http.get("/numbers", headers=auth).json()["decided"] == 1
    assert len(http.get(f"/cases/{case_id}/trace", headers=auth).json()) >= 2
    assert http.get("/cases/999/trace", headers=auth).status_code == 404
    assert http.get("/numbers").status_code == 401 == http.get(f"/cases/{case_id}/trace").status_code


def test_a_rollout_counts_what_would_have_been_wrongly_approved(tmp_path):
    bench = Bench(tmp_path, [make("clean", n) for n in range(4)] + [make("price_high", 4)])
    bench.desk.policy = Policy(auto_up_to=0)
    ids = [bench.send(c) for c in bench.cases]
    bench.drain()
    assert {bench.state(i) for i in ids} == {"in_review"}
    bench.desk.approve(ids[0], bench.version(ids[0]), "checked by hand", CLERK)  # a clerk may
    bench.desk.reject(ids[1], bench.version(ids[1]), "never ordered", CLERK)
    bench.desk.correct(ids[2], bench.version(ids[2]), {"invoice_date": "2026-10-01"}, "misread", CLERK)
    bench.desk.approve(ids[2], bench.version(ids[2]), "now right", CLERK)
    assert numbers(bench.store)["held_though_clean"] == {"held": 4, "settled": 3, "would_be_wrong": 2}
