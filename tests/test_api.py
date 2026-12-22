import pytest
from fastapi.testclient import TestClient
from helpers import Bench, make, pdf

from desk.api import create_app
from desk.workflow.access import ROLES, add_user, find_user


@pytest.fixture
def web(tmp_path):
    bench = Bench(tmp_path, [make("price_high")])
    bench.http = TestClient(create_app(bench.desk))
    bench.auth = {r: {"Authorization": f"Bearer {add_user(bench.store, r, r)}"} for r in ROLES}
    return bench


def upload(web, role="clerk"):
    return web.http.post("/cases", content=pdf(web.cases[0]), headers=web.auth[role])


def test_a_clerk_clears_a_case_over_http(web):
    first, again = upload(web), upload(web)
    assert (first.status_code, again.status_code) == (201, 200)
    case_id = first.json()["id"]
    assert again.json() == {"id": case_id, "new": False}
    web.drain()
    [case] = web.http.get("/cases", headers=web.auth["clerk"]).json()
    assert case["decision"]["findings"][0]["code"] == "PRICE_VARIANCE"
    page = web.http.get(f"/cases/{case_id}/document", headers=web.auth["clerk"])
    assert page.content == pdf(web.cases[0]) and page.headers["x-content-type-options"] == "nosniff"
    body = {"version": case["version"], "reason": "agreed with the buyer"}
    done = web.http.post(f"/cases/{case_id}/approve", json=body, headers=web.auth["clerk"])
    assert done.json()["state"] == "approved"
    stale = web.http.post(f"/cases/{case_id}/reject", json=body, headers=web.auth["clerk"])
    assert stale.status_code == 409
    web.drain()
    log = web.http.get(f"/cases/{case_id}/audit", headers=web.auth["auditor"]).json()
    assert [e["action"] for e in log] == ["received", "sent_again", "read", "decided", "approved", "posted"]
    assert log[4]["actor"] == "clerk" and log[4]["detail"]["overrode"] == ["PRICE_VARIANCE"]


CALLS = {
    "send": ("POST", "/cases"),
    "view": ("GET", "/cases"),
    "correct": ("POST", "/cases/999/correct"),
    "approve": ("POST", "/cases/999/approve"),
    "reject": ("POST", "/cases/999/reject"),
    "retry": ("POST", "/cases/999/retry"),
    "audit": ("GET", "/audit/check"),
}


@pytest.mark.parametrize("permission", CALLS)
def test_each_role_can_do_only_its_own_work(web, permission):
    method, path = CALLS[permission]
    body = {"version": 1, "reason": "test", "changes": {"total": "1"}} if "999" in path else None
    for role, allowed in ROLES.items():
        status = web.http.request(method, path, json=body, headers=web.auth[role]).status_code
        assert (status != 403) is (permission in allowed), (role, status)
    for bad in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Bearer "}):
        assert web.http.request(method, path, json=body, headers=bad).status_code == 401


def test_every_route_but_health_needs_a_token(web):
    for path, methods in web.http.get("/openapi.json").json()["paths"].items():
        for method in methods:
            status = web.http.request(method, path.replace("{case_id}", "1")).status_code
            assert status == (200 if path == "/health" else 401), path


def test_bad_requests_are_explained(web):
    clerk = web.auth["clerk"]
    assert web.http.post("/cases", content=b"hello", headers=clerk).status_code == 415
    assert web.http.post("/cases", content=b"%PDF-" + b"0" * 20_000_001, headers=clerk).status_code == 413
    assert web.http.get("/cases/999", headers=clerk).status_code == 404
    assert web.http.get("/cases?state=nonsense", headers=clerk).status_code == 422
    assert web.http.get("/cases?limit=9999", headers=clerk).status_code == 422
    no_reason = {"version": 1, "reason": ""}
    assert web.http.post("/cases/1/approve", json=no_reason, headers=clerk).status_code == 422


def test_an_erp_outage_is_a_503_and_the_case_is_unchanged(web):
    case_id = upload(web).json()["id"]
    web.drain()
    version = web.version(case_id)
    web.erp.open_until = web.clock.now + 60
    body = {"version": version, "reason": "fine"}
    answer = web.http.post(f"/cases/{case_id}/approve", json=body, headers=web.auth["clerk"])
    assert answer.status_code == 503 and web.version(case_id) == version


def test_a_new_token_replaces_the_old_one_and_is_not_stored(web):
    old = add_user(web.store, "sam", "clerk")
    new = add_user(web.store, "sam", "auditor")
    assert find_user(web.store, old) is None and find_user(web.store, new).role == "auditor"
    assert new.encode() not in web.store.path.read_bytes()


def test_a_long_queue_costs_no_more_connections_than_a_short_one(web, monkeypatch):
    upload(web)
    web.drain()
    opened, connect = [], web.store._connect
    monkeypatch.setattr(web.store, "_connect", lambda: opened.append(1) or connect())

    def cost():
        opened.clear()
        found = web.http.get("/cases", headers=web.auth["clerk"]).json()
        assert all(c["decision"]["findings"] for c in found)
        return len(opened), len(found)

    short = cost()
    for n in range(5):
        web.send(web.cases[0], copy=str(n).encode())
    web.drain()
    assert (short[1], cost()) == (1, (short[0], 6))
