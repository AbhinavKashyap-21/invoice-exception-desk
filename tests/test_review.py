"""What the review screen is given: page images, positions of values, the ERP's side, and who may approve."""

import json
import re

import pytest
from fastapi.testclient import TestClient
from helpers import CLERK, MANAGER, Bench, make

from desk import parse
from desk.api import WEB, create_app
from desk.domain import norm_id
from desk.extract.pages import places, prepare, sheets
from desk.synth.render import LAYOUTS, render
from desk.synth.scenarios import build_case, build_split
from desk.workflow.access import add_user
from desk.workflow.store import Conflict


def words_in(page, box):
    x0, y0, x1, y1 = (
        box[0] * page["width"],
        box[1] * page["height"],
        box[2] * page["width"],
        box[3] * page["height"],
    )
    inside = [
        w for row in page["rows"] for w in row
        if x0 - 0.5 <= w[0] and w[2] <= x1 + 0.5 and y0 - 0.5 <= w[1] and w[3] <= y1 + 0.5
    ]  # fmt: skip
    return " ".join(w[4] for w in inside)


def shows(text, value):
    if isinstance(value, str):
        return norm_id(text) == norm_id(value)
    return value in (parse.number(text), parse.day(text))


def test_every_value_is_found_where_it_is_printed(tmp_path):
    """Checked against the page itself, for all digital invoices of two sets and all four layouts."""
    checked = 0
    cases = [c for split in ("dev", "heldout") for c in build_split(split) if c.route == "digital"][::2]
    assert {c.layout for c in cases} == LAYOUTS.keys()
    for case in cases:
        render(case, tmp_path / f"{case.id}.pdf")
        prepare(tmp_path / f"{case.id}.pdf", tmp_path / case.id, 20)
        pages, invoice = sheets(tmp_path / case.id), parse.invoice(case.invoice)
        found = places(pages, invoice)
        wanted = {k: getattr(invoice, k) for k in case.invoice if k != "lines"}
        for n, line in enumerate(invoice.lines):
            wanted |= {f"lines.{n}.{k}": getattr(line, k) for k in ("quantity", "unit_price", "amount")}
        for name, value in wanted.items():
            if value is None:
                assert name not in found
                continue
            text = words_in(pages[found[name]["page"]], found[name]["box"])
            assert shows(text, value), (case.id, name, text)
            checked += 1
        boxes = [json.dumps(found[k]) for k in ("subtotal", "tax", "total")]
        assert len(set(boxes)) == 3
    assert checked > 500


def test_a_value_that_is_not_printed_gets_no_place(tmp_path):
    case = make()
    render(case, tmp_path / "a.pdf")
    prepare(tmp_path / "a.pdf", tmp_path / "a", 20)
    wrong = parse.invoice(case.invoice | {"total": "1.23", "vendor_tax_id": "11-1"})
    assert not {"total", "vendor_tax_id"} & places(sheets(tmp_path / "a"), wrong).keys()


def test_a_scan_has_images_but_no_places_and_a_broken_file_leaves_nothing(tmp_path):
    case = build_case("dev", 1, "clean", "scan", "classic", 1)
    render(case, tmp_path / "a.pdf")
    prepare(tmp_path / "a.pdf", tmp_path / "a", 20)
    assert (tmp_path / "a/0.jpg").read_bytes()[:2] == b"\xff\xd8"
    assert places(sheets(tmp_path / "a"), parse.invoice(case.invoice)) == {}
    (tmp_path / "b.pdf").write_bytes(b"%PDF-1.7 cut off")
    with pytest.raises(Exception, match="open"):
        prepare(tmp_path / "b.pdf", tmp_path / "b", 20)
    assert not list(tmp_path.glob("b*/")) and not list(tmp_path.glob("*.part"))


def waiting(tmp_path, scenario):
    bench = Bench(tmp_path, [make(scenario)])
    case_id = bench.send(bench.cases[0])
    bench.drain()
    return bench, case_id


def test_the_review_shows_the_order_beside_the_invoice(tmp_path):
    bench, case_id = waiting(tmp_path, "price_high")
    seen = bench.desk.review(bench.store.case(case_id), CLERK)
    line = seen["erp"]["lines"][0]
    assert float(line["unit_price"]) < float(bench.cases[0].invoice["lines"][0]["unit_price"])
    assert seen["cannot_approve"] == []
    [finding] = bench.store.latest_decision(case_id)["findings"]
    assert finding["where"] == "lines.0.unit_price"


def test_the_review_says_who_may_approve(tmp_path):
    bench, case_id = waiting(tmp_path, "bank_changed")
    case = bench.store.case(case_id)
    assert "manager" in bench.desk.review(case, CLERK)["cannot_approve"][0]
    assert bench.desk.review(case, MANAGER)["cannot_approve"] == []


def test_the_review_still_opens_when_the_erp_is_down(tmp_path):
    bench, case_id = waiting(tmp_path, "price_high")
    bench.erp.open_until = bench.clock.now + 60
    seen = bench.desk.review(bench.store.case(case_id), CLERK)
    assert seen["erp_down"] and seen["cannot_approve"]


def test_a_known_problem_that_got_worse_is_shown_before_approval(tmp_path):
    bench, case_id = waiting(tmp_path, "price_high")
    bench.data["orders"][0]["lines"][0]["unit_price"] = "0.01"  # the same code, a different reason
    with pytest.raises(Conflict, match="PRICE_VARIANCE"):
        bench.desk.approve(case_id, bench.version(case_id), "agreed", CLERK)


def test_an_unreadable_file_can_be_rejected(tmp_path):
    bench = Bench(tmp_path, [make()])
    case_id, _ = bench.desk.ingest(b"%PDF-1.7 junk", "cleo")
    for _ in range(5):
        bench.drain()
        bench.clock.now += 301
    assert bench.state(case_id) == "failed"
    bench.desk.reject(case_id, bench.version(case_id), "an empty file", CLERK)
    assert bench.state(case_id) == "rejected"


def test_the_screen_is_served_with_strict_rules_and_page_images_need_a_token(tmp_path):
    bench, case_id = waiting(tmp_path, "price_high")
    http = TestClient(create_app(bench.desk))
    home = http.get("/")
    rules = home.headers["content-security-policy"]
    assert home.status_code == 200 and "default-src 'none'" in rules and "unsafe" not in rules
    assert "<script>" not in home.text and "style=" not in home.text
    scripts = "".join((WEB / name).read_text(encoding="utf-8") for name in ("app.js", "motion.js"))
    assert "innerHTML" not in scripts and "insertAdjacentHTML" not in scripts
    # Only sites that preview a shared link read this address. The browser never fetches it.
    fetched = re.sub(r'<meta property="og:image" content="https://[^"]+">', "", home.text, count=1)
    assert "font-src 'self'" in rules and "https://" not in fetched  # nothing is fetched from anyone else
    for asset in re.findall(r'"(/web/[^"]+)"', home.text):
        assert http.get(asset).status_code == 200
    styles = http.get("/web/app.css").text
    assert "prefers-reduced-motion" in styles and 'data-theme="dark"' in home.text
    parts = styles.split("[data-theme=light] {")
    dark, light = (set(re.findall(r"(--[a-z-]+): [^;]*(?:#|rgb)", part)) for part in parts[:2])
    fixed = {"--paper-ink", "--paper-soft", "--pencil", "--stamp-good"}  # paper is paper in both
    assert dark - light == fixed  # a colour set for one theme only is unreadable in the other
    folder = bench.desk.page_folder(bench.store.case(case_id))
    folder.mkdir()
    (folder / "0.jpg").write_bytes(b"\xff\xd8image")
    auth = {"Authorization": f"Bearer {add_user(bench.store, 'cleo', 'clerk')}"}
    assert http.get(f"/cases/{case_id}/pages/0").status_code == 401
    page = http.get(f"/cases/{case_id}/pages/0", headers=auth)
    assert page.content == b"\xff\xd8image" and page.headers["cache-control"] == "no-store"
    assert http.get(f"/cases/{case_id}/pages/7", headers=auth).status_code == 404
    assert http.get("/summary", headers=auth).json()["in_review"] == 1
    assert http.get("/me", headers=auth).json()["may"] == ["approve", "correct", "reject", "send", "view"]
