import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from helpers import CLERK, CLERK2, MANAGER, Bench, make

from desk.erp.client import ErpError
from desk.erp.server import Faults
from desk.extract.reader import UnreadableDocument
from desk.workflow.service import CannotApprove, NotAllowed
from desk.workflow.store import Conflict, Store
from desk.workflow.worker import POST_ATTEMPTS, READ_ATTEMPTS, Worker


def one(tmp_path, scenario="clean", faults=None):
    bench = Bench(tmp_path, [make(scenario)], faults)
    case_id = bench.send(bench.cases[0])
    bench.drain()
    return bench, case_id


def test_a_clean_invoice_is_posted_and_a_problem_waits(tmp_path):
    bench = Bench(tmp_path, [make(index=1), make("price_high", 2)])
    clean, problem = (bench.send(c) for c in bench.cases)
    bench.drain()
    assert bench.state(clean) == "posted" and bench.store.case(clean)["erp_id"]
    assert bench.state(problem) == "in_review" and bench.codes(problem) == {"PRICE_VARIANCE"}


def test_the_same_file_opens_one_case(tmp_path):
    bench = Bench(tmp_path, [make()])
    assert bench.send(bench.cases[0]) == bench.send(bench.cases[0])


def test_the_same_invoice_in_two_files_is_paid_once(tmp_path):
    """Both are decided before either is posted, so the ERP cannot know about the first."""
    bench = Bench(tmp_path, [make()])
    first, second = bench.send(bench.cases[0]), bench.send(bench.cases[0], b" scanned again")
    while bench.worker.case_one():
        pass
    assert (bench.state(first), bench.state(second)) == ("approved", "in_review")
    assert "DUPLICATE_INVOICE" in bench.codes(second)
    bench.drain()
    assert len(bench.app.state.posted) == 1


def two_for_the_same_goods(tmp_path):
    """Two different invoices on one order. Each fits the goods received; together they do not."""
    a = make("part_delivery")
    b = make("part_delivery")
    b.invoice = b.invoice | {"invoice_number": "INV-777", "invoice_date": "2026-12-01"}
    bench = Bench(tmp_path, [a])
    return bench, bench.send(a), bench.send(b)


def test_two_invoices_cannot_both_bill_the_same_goods(tmp_path):
    bench, first, second = two_for_the_same_goods(tmp_path)
    while bench.worker.case_one():
        pass
    assert (bench.state(first), bench.codes(second)) == ("approved", {"QTY_OVER_RECEIVED"})


def test_nor_when_two_workers_decide_at_the_same_moment(tmp_path):
    bench, first, second = two_for_the_same_goods(tmp_path)
    for case in [bench.store.claim("cases", 600) for _ in range(2)]:  # read both, decide neither
        bench.worker._read(case)
    looked = bench.desk.look

    def slow_look(case, raced=[]):  # noqa: B006
        result = looked(case)
        if not raced:  # while the first is deciding, the other is decided and saved
            raced.append(1)
            assert bench.desk.decide(bench.store.case(second)) == "approved"
        return result

    bench.desk.look = slow_look
    assert bench.desk.decide(bench.store.case(first)) == "in_review"
    assert bench.codes(first) == {"QTY_OVER_RECEIVED"}


def test_a_refused_posting_goes_back_to_a_person(tmp_path):
    bench = Bench(tmp_path, [make()])
    case_id = bench.send(bench.cases[0])
    while bench.worker.case_one():
        pass
    with bench.store.write() as conn:
        conn.execute("UPDATE outbox SET body = '{}'")
    bench.drain()
    case = bench.store.case(case_id)
    assert case["state"] == "in_review" and "refused" in case["problem"]
    bench.desk.approve(case_id, case["version"], "sent again", CLERK)  # its key is free again
    bench.drain()
    assert bench.state(case_id) == "posted"


def test_an_outage_ends_in_post_failed_and_an_operator_can_retry(tmp_path):
    bench = Bench(tmp_path, [make()])
    case_id = bench.send(bench.cases[0])
    while bench.worker.case_one():
        pass
    send, tries = bench.erp.send_posting, []

    def down(key, body):
        tries.append(key)
        raise ErpError("down")

    bench.erp.send_posting = down
    for _ in range(POST_ATTEMPTS + 3):
        bench.drain()
        bench.clock.now += 301
    assert bench.state(case_id) == "post_failed" and len(tries) == POST_ATTEMPTS and len(set(tries)) == 1
    bench.erp.send_posting = send
    bench.desk.retry_posting(case_id, bench.version(case_id), MANAGER)
    bench.drain()
    assert bench.state(case_id) == "posted"


def test_deciding_waits_for_the_erp_however_long_it_takes(tmp_path):
    bench, case_id = one(tmp_path, faults=Faults(unavailable=1))
    for _ in range(20):
        bench.clock.now += 301
        bench.drain()
    assert bench.state(case_id) == "extracted" and bench.store.case(case_id)["problem"]


@pytest.mark.parametrize(
    "error,tries", [(UnreadableDocument("locked"), 1), (OSError("model"), READ_ATTEMPTS)]
)
def test_an_unreadable_file_reaches_a_person_who_types_it_in(tmp_path, error, tries):
    bench = Bench(tmp_path, [make()])
    calls = []

    class Broken:
        def read(self, path):
            calls.append(path)
            raise error

    case_id = bench.send(bench.cases[0])
    worker = Worker(bench.desk, Broken())
    for _ in range(READ_ATTEMPTS + 2):
        worker.run_once()
        bench.clock.now += 301
    assert bench.state(case_id) == "failed" and len(calls) == tries
    bench.desk.correct(case_id, bench.version(case_id), bench.cases[0].invoice, "typed", CLERK)
    assert bench.state(case_id) == "in_review" and bench.codes(case_id) == set()
    with pytest.raises(NotAllowed):  # whoever typed the amounts cannot approve them
        bench.desk.approve(case_id, bench.version(case_id), "fine", CLERK)
    bench.desk.approve(case_id, bench.version(case_id), "fine", CLERK2)
    bench.drain()
    assert bench.state(case_id) == "posted"


def test_a_clerk_cannot_approve_what_needs_a_manager(tmp_path):
    bench, case_id = one(tmp_path, "bank_changed")
    version = bench.version(case_id)
    with pytest.raises(NotAllowed):
        bench.desk.approve(case_id, version, "looks fine", CLERK)
    bench.desk.approve(case_id, version, "called the vendor", MANAGER)
    bench.drain()
    assert bench.state(case_id) == "posted"


@pytest.mark.parametrize("scenario", ["duplicate", "duplicate_reformatted", "vendor_unknown", "no_po"])
def test_nobody_can_approve_what_must_not_be_posted(tmp_path, scenario):
    bench, case_id = one(tmp_path, scenario)
    before = len(bench.app.state.posted)
    with pytest.raises(CannotApprove):
        bench.desk.approve(case_id, bench.version(case_id), "please", MANAGER)
    bench.drain()
    assert bench.state(case_id) == "in_review" and len(bench.app.state.posted) == before


def test_a_manager_can_approve_a_lookalike_with_its_own_number(tmp_path):
    bench, case_id = one(tmp_path, "duplicate_renumbered")
    bench.desk.approve(case_id, bench.version(case_id), "a repeat order", MANAGER)


def test_the_erp_is_checked_again_when_a_person_approves(tmp_path):
    bench, case_id = one(tmp_path, "price_high")
    bench.data["vendors"][0]["status"] = "blocked"
    old = bench.version(case_id)
    with pytest.raises(Conflict, match="VENDOR_BLOCKED"):
        bench.desk.approve(case_id, old, "ok", MANAGER)
    assert bench.codes(case_id) == {"PRICE_VARIANCE", "VENDOR_BLOCKED"} and bench.version(case_id) > old


def test_of_two_people_acting_at_once_one_wins(tmp_path):
    bench, case_id = one(tmp_path, "price_high")
    version = bench.version(case_id)

    def act(action):
        try:
            action(case_id, version, "decided", MANAGER)
            return "done"
        except Conflict:
            return "conflict"

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(act, (bench.desk.approve, bench.desk.reject)))
    assert sorted(results) == ["conflict", "done"]


def test_a_correction_runs_the_rules_again(tmp_path):
    bench, case_id = one(tmp_path, "no_po")
    order = bench.data["orders"][0]["number"]
    bench.desk.correct(case_id, bench.version(case_id), {"po_number": order}, "asked the buyer", CLERK)
    assert bench.codes(case_id) == set()
    bench.desk.approve(
        case_id, bench.version(case_id), "ok", CLERK
    )  # a PO number is not an amount or account
    bench.drain()
    assert bench.state(case_id) == "posted"


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"state": "posted"},
        {"total": "lots"},
        {"total": {"a": 1}},
        {"lines": "none"},
        {"lines": [{"description": "x"}]},
    ],
)
def test_a_bad_correction_changes_nothing(tmp_path, changes):
    bench, case_id = one(tmp_path, "no_po")
    before = bench.store.case(case_id)
    with pytest.raises(ValueError):
        bench.desk.correct(case_id, before["version"], changes, "x", CLERK)
    assert bench.store.case(case_id) == before


def test_only_listed_moves_are_possible(tmp_path):
    bench, case_id = one(tmp_path)
    with pytest.raises(Conflict), bench.store.write() as conn:
        bench.store.move(conn, bench.store.case(case_id), "in_review", "x", "reopened")


def test_the_audit_log_refuses_changes_and_shows_tampering(tmp_path):
    bench, case_id = one(tmp_path, "bank_changed")
    for sql in ("UPDATE audit_events SET actor = 'x'", "DELETE FROM audit_events"):
        with pytest.raises(sqlite3.IntegrityError), bench.store.write() as conn:
            conn.execute(sql)
    assert bench.store.check_audit() is None
    with bench.store.write() as conn:  # someone with the file itself can remove the guard, but not hide it
        conn.execute("DROP TRIGGER audit_no_update")
        conn.execute("UPDATE audit_events SET actor = 'x' WHERE id = 2")
    assert bench.store.check_audit() == 2


def test_the_audit_log_holds_no_full_bank_account(tmp_path):
    bench, case_id = one(tmp_path, "no_po")
    new = "US99 1111 2222 3333 4444"
    bench.desk.correct(case_id, bench.version(case_id), {"bank_account": new}, "x", CLERK)
    text = " ".join(r["detail"] for r in bench.store.rows("SELECT detail FROM audit_events"))
    assert "4444" in text and "3333" not in text


def test_the_store_opens_again_with_its_data(tmp_path):
    bench, case_id = one(tmp_path)
    assert Store(tmp_path / "desk.db").case(case_id)["state"] == "posted"
