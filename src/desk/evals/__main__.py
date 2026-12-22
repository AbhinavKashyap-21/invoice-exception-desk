"""Scores PDF in, decision out: `python -m desk.evals --split dev`.

Model replies are cached in data/cache, so changing a rule and scoring again costs nothing. A new prompt or
model makes new calls. The held-out split is for releases: run it once, then stop tuning.
"""

import argparse
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from desk import parse
from desk.assess import assess
from desk.domain import Invoice, norm_id
from desk.erp.client import ErpClient
from desk.erp.server import create_app
from desk.evals.recordings import Recorder, save
from desk.extract.llm import Model, ModelError
from desk.extract.reader import HEADER, SYSTEM, InvoiceReader, fingerprint
from desk.policy import Policy
from desk.synth.__main__ import SETS


def same(a, b) -> bool:
    return norm_id(a) == norm_id(b) if isinstance(a or b, str) else a == b


def field_errors(read: Invoice, truth: Invoice) -> list[str]:
    return [n for n in HEADER if not same(getattr(read, n), getattr(truth, n))]


def line_errors(read: Invoice, truth: Invoice) -> int:
    """True lines whose quantity, price or amount was not read correctly, plus any invented lines."""
    wrong = abs(len(read.lines) - len(truth.lines))
    for a, b in zip(read.lines, truth.lines, strict=False):
        wrong += (a.quantity, a.unit_price, a.amount) != (b.quantity, b.unit_price, b.amount)
    return wrong


def score_case(case: dict, folder: Path, reader: InvoiceReader, erp: ErpClient) -> dict:
    row = {k: case[k] for k in ("id", "scenario", "route", "layout", "expected")}
    truth = parse.invoice(case["invoice"])
    row["true_lines"] = len(truth.lines)
    try:
        reading = reader.read(folder / f"{case['id']}.pdf")
    except ModelError as error:  # an unread invoice goes to a person
        return row | {
            "failed": str(error), "outcome": "review", "codes": [], "field_errors": list(HEADER),
            "line_errors": len(truth.lines), "doubts": [], "seconds": 0, "tokens": {},
        }  # fmt: skip
    result = assess(reading, erp)
    decision = result.decision
    return row | {
        "failed": "",
        "routed": reading.route,
        "outcome": decision.outcome,
        "codes": sorted(decision.codes),
        "field_errors": field_errors(reading.invoice, truth),
        "line_errors": line_errors(reading.invoice, truth),
        "doubts": result.invoice.doubts,
        "settled": result.settled,
        "seconds": max(r.seconds for r in reading.replies),  # scan readers run side by side
        "tokens": {r.model: [r.input_tokens, r.output_tokens] for r in reading.replies},
    }


def summarise(rows: list[dict]) -> dict:
    clean = [r for r in rows if not r["expected"]]
    problem = [r for r in rows if r["expected"]]
    approved = [r for r in rows if r["outcome"] == "approve"]
    seconds = sorted(r["seconds"] for r in rows if not r["failed"])
    out = {
        "invoices": len(rows),
        "problem_invoices": len(problem),
        "clean_invoices": len(clean),
        "wrong_approvals": sum(r["outcome"] == "approve" for r in problem),
        "approved_with_a_misread": sum(bool(r["field_errors"] or r["line_errors"]) for r in approved),
        "right_code": sum(set(r["expected"]) <= set(r["codes"]) for r in problem),
        "exact_codes": sum(set(r["expected"]) == set(r["codes"]) for r in problem),
        "clean_approved": sum(r["outcome"] == "approve" for r in clean),
        "failed_reads": sum(bool(r["failed"]) for r in rows),
        "p95_seconds": seconds[max(0, -(-len(seconds) * 95 // 100) - 1)] if seconds else None,
    }
    for route in ("digital", "scan"):
        part = [r for r in rows if r["route"] == route]
        fields = len(part) * len(HEADER)
        out[route] = {
            "invoices": len(part),
            "header_fields": fields,
            "header_correct": fields - sum(len(r["field_errors"]) for r in part),
            "lines": sum(r["true_lines"] for r in part),
            "line_errors": sum(r["line_errors"] for r in part),
            "misread_fields": dict(Counter(f for r in part for f in r["field_errors"]).most_common()),
            "clean": sum(not r["expected"] for r in part),
            "clean_approved": sum(not r["expected"] and r["outcome"] == "approve" for r in part),
        }
    return out


def report(name: str, s: dict, rows: list[dict]) -> str:
    def share(a: int, b: int) -> str:
        return f"{a} of {b} ({a / b:.1%})" if b else "none"

    problem, clean = s["problem_invoices"], s["clean_invoices"]
    dig, scan = s["digital"], s["scan"]
    lines = [
        f"# {name}",
        "",
        "Synthetic invoices. See the limits in section 11 of the design document.",
        "",
        "| Measure | Result | Target |",
        "|---|---|---|",
        f"| Wrong approvals | {s['wrong_approvals']} of {problem} | 0 |",
        f"| Approved with any misread value | {s['approved_with_a_misread']} | 0 |",
        f"| Header fields, digital | {share(dig['header_correct'], dig['header_fields'])} | 98% |",
        f"| Header fields, scans | {share(scan['header_correct'], scan['header_fields'])} | 90% |",
        f"| Problems given the right code | {share(s['right_code'], problem)} | 90% |",
        f"| Clean invoices approved | {share(s['clean_approved'], clean)} | 70% |",
        f"| ... digital | {share(dig['clean_approved'], dig['clean'])} | |",
        f"| ... scans | {share(scan['clean_approved'], scan['clean'])} | |",
        f"| Model time, 95th percentile | {s['p95_seconds']} s | 60 s |",
        f"| Line rows misread, digital | {dig['line_errors']} of {dig['lines']} | |",
        f"| Line rows misread, scans | {scan['line_errors']} of {scan['lines']} | |",
        f"| Could not be read | {s['failed_reads']} | |",
        "",
        "## Cases that did not go as labelled",
        "",
        "| Case | Scenario | Kind | Expected | Got | Doubts or misreads |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        if set(r["codes"]) != set(r["expected"]) or r["failed"]:
            why = r["failed"] or ", ".join(r["doubts"][:4] or r["field_errors"]) or "-"
            lines.append(
                f"| {r['id']} | {r['scenario']} | {r['route']}, {r['layout']} | "
                f"{', '.join(r['expected']) or 'approve'} | {', '.join(r['codes']) or r['outcome']} | {why} |"
            )
    return "\n".join(lines) + "\n"


def load_cases(split: str) -> list[dict]:
    return json.loads((Path("data") / split / "labels.json").read_text(encoding="utf-8"))


def evaluate(split: str, cases: list[dict], make, system: str = SYSTEM, workers: int = 8) -> list[dict]:
    """Scores every case. `make(case, model_name)` gives the model that reads it."""
    folder = Path("data") / split
    http: httpx.Client = TestClient(create_app(json.loads((folder / "erp.json").read_text(encoding="utf-8"))))
    erp = ErpClient(http)

    def one(case: dict) -> dict:
        return score_case(case, folder, InvoiceReader(lambda name: make(case, name), system), erp)

    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, cases))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=SETS, default="dev")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--prompt", type=Path, help="a prompt to try in place of the one in use")
    parser.add_argument(
        "--record", type=Path, nargs="?", const=Path("evals/recordings"), help="save the answers for the gate"
    )
    args = parser.parse_args()
    system = args.prompt.read_text(encoding="utf-8") if args.prompt else SYSTEM
    start, kept = time.monotonic(), []

    def make(case: dict, name: str):
        model = Model(name, cache=Path("data/cache"))
        return Recorder(model, case, kept) if args.record else model

    rows = evaluate(args.split, load_cases(args.split), make, system, args.workers)
    if args.record:
        save(args.record / f"{args.split}.jsonl", fingerprint(system), kept)
    summary = summarise(rows)
    out = Path("evals/reports")
    out.mkdir(parents=True, exist_ok=True)
    name = f"{date.today()}-{args.split}-{fingerprint(system)}"
    text = report(name, summary, rows)
    if not args.prompt:  # a trial is printed, not kept
        (out / f"{name}.md").write_text(text, encoding="utf-8")
        full = {"policy": Policy().version, "summary": summary, "rows": rows}
        (out / f"{name}.json").write_text(json.dumps(full, indent=1), encoding="utf-8")
    print(text, f"\n{time.monotonic() - start:.0f} s")


if __name__ == "__main__":
    main()
