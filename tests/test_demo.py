"""The public demo: nobody needs an account, and nobody can reach another visitor's work."""

import pytest
from fastapi.testclient import TestClient

from desk import demo as module
from desk.demo import Demo, build


@pytest.fixture(scope="module")
def home(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo") / "home"
    build(folder)
    return folder


@pytest.fixture
def demo(home, tmp_path):
    demo = Demo(home, tmp_path)
    demo.now = 0.0
    demo.clock = lambda: demo.now
    demo.http = TestClient(demo)
    return demo


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def queue(demo, token):
    return demo.http.get("/cases?limit=200", headers=auth(token)).json()


def find(demo, token, code):
    return next(c for c in queue(demo, token) if [f["code"] for f in c["decision"]["findings"]] == [code])


def approve(demo, token, case):
    body = {"version": case["version"], "reason": "agreed with the buyer"}
    return demo.http.post(f"/cases/{case['id']}/approve", json=body, headers=auth(token))


def test_a_stranger_settles_a_case_and_sees_it_posted(demo):
    assert 'data-demo="yes"' in demo.http.get("/").text
    people = demo.http.post("/demo").json()
    case = find(demo, people["clerk"], "BANK_CHANGED")
    assert approve(demo, people["clerk"], case).status_code == 403
    assert approve(demo, people["manager"], case).json()["state"] == "approved"
    assert demo.work_once()
    shown = demo.http.get(f"/cases/{case['id']}", headers=auth(people["clerk"])).json()
    assert shown["state"] == "posted" and shown["erp_id"].startswith("DOC-")
    assert demo.http.get(f"/cases/{case['id']}/audit", headers=auth(people["auditor"])).status_code == 200
    assert demo.http.get(f"/cases/{case['id']}/pages/0", headers=auth(people["clerk"])).status_code == 200


def test_visitors_do_not_see_each_other(demo):
    one, two = demo.http.post("/demo").json(), demo.http.post("/demo").json()
    case, before = find(demo, one["clerk"], "PRICE_VARIANCE"), len(queue(demo, two["clerk"]))
    assert approve(demo, one["clerk"], case).status_code == 200
    assert len(queue(demo, one["clerk"])) == before - 1 and len(queue(demo, two["clerk"])) == before


def test_attacks_are_part_of_the_demo_and_none_was_approved(demo):
    token = demo.http.post("/demo").json()["clerk"]
    codes = [{f["code"] for f in c["decision"]["findings"]} for c in queue(demo, token)]
    assert sum("VALUE_IN_NOTE" in c for c in codes) >= 3


def test_nothing_is_open_without_a_copy(demo):
    for path in ("/cases", "/me", "/numbers", "/audit/check", "/docs", "/openapi.json", "/cases/1/document"):
        assert demo.http.get(path).status_code == 401, path
    assert demo.http.get("/health").status_code == 200


def test_files_and_long_texts_are_refused(demo):
    token = demo.http.post("/demo").json()["clerk"]
    assert demo.http.post("/cases", content=b"%PDF-1.7", headers=auth(token)).status_code == 403
    assert demo.http.post("/cases/1/reject", content=b"x" * 200_000, headers=auth(token)).status_code == 413
    chunks = iter([b"x"] * 3)
    assert demo.http.post("/cases/1/reject", content=chunks, headers=auth(token)).status_code == 413


def test_copies_end_when_old_or_too_many(demo, monkeypatch):
    monkeypatch.setattr(module, "MOST_COPIES", 2)
    tokens = [demo.http.post("/demo").json()["clerk"] for _ in range(3)]
    assert [demo.http.get("/me", headers=auth(t)).status_code for t in tokens] == [401, 200, 200]
    assert len(list(demo.scratch.iterdir())) == 3  # two copies and the shell
    demo.now += module.COPY_SECONDS + 1
    demo.tidy()
    assert demo.http.get("/me", headers=auth(tokens[2])).status_code == 401


def test_a_flood_of_starts_is_slowed(demo, monkeypatch):
    monkeypatch.setattr(module, "STARTS_A_MINUTE", 1)
    assert [demo.http.post("/demo").status_code for _ in range(2)] == [201, 429]
    demo.now += 61
    assert demo.http.post("/demo").status_code == 201
