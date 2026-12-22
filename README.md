# Invoice Exception Desk

Reads supplier invoices, checks them against the ERP, approves the clean ones and sends the rest to a person with
the reason. A language model reads the page; plain, tested code makes the decision.

![The review desk: the invoice page with the changed bank account highlighted, beside the account on record](docs/review-desk.jpg)

Start with the [system design](docs/SYSTEM_DESIGN.md). It covers the architecture, the rejected options, the phases and
a glossary of the technical terms.

**Status:** phases 1 to 4 of 6 are built: reading, rules, a crash-safe workflow, an HTTP API with roles, and the review
desk. It is not deployed. All data is synthetic.

## Results, 2026-12-22

| Measure | Target | Held-out (70) | Stress: damaged scans (50) |
|---|---|---|---|
| Problem invoices wrongly approved | 0 | **0 of 40** | **0 of 40** |
| Approved with a misread value | 0 | 0 | 0 |
| Header fields read correctly, digital | 98% | 350 of 350 | - |
| Header fields read correctly, scans | 90% | 348 of 350 | 298 of 500 |
| Problems given the right code | 90% | 39 of 40 | 17 of 40 |
| Clean invoices approved without a person | 70% | 30 of 30 | 0 of 10 |
| Model time, 95th percentile | 60 s | 53 s | 75 s |

The stress column is the point of the design: when 40% of header fields are misread, nothing is approved.

How far to trust this:

- With 0 failures in 40, the true rate of wrong approvals could still be about 7%. A pilot needs many more cases.
- The invoices are synthetic and regular. Real ones will score lower.
- The rules were frozen before the held-out set was run, once. One rule was added since (a missing tax ID goes to a
  person); dev and stress were scored again and did not change, held-out was not. Dev results and the weaker first dev run are in
  [evals/reports](evals/reports).
- Times were measured with 12 invoices in progress at once, so they include waiting at the endpoint.

## Safe to kill

The worker was stopped at each of its 7 steps, and two workers were killed at random over 36 invoices while the mock ERP
dropped replies. Nothing was lost and nothing was posted twice (`tests/test_crash.py`). The tests were checked too:
with the idempotency key removed, the same run posts invoices twice and fails.

## Run it

    pip install -e ".[dev]"
    python -m desk.synth                  # writes the labelled invoices to data/
    pytest -q                             # no model or network needed
    python -m desk.evals --split dev      # needs the Databricks CLI, logged in
    python -m desk demo                   # the whole desk; prints a sign-in link for each role

The demo reads 51 invoices with the models the first time, and from `data/cache` after that.

To run the parts separately, start each of these in its own terminal:

    uvicorn --factory desk.erp.server:from_env --port 8100    # mock ERP; ERP_FAULT_RATE=0.1 makes it misbehave
    uvicorn --factory desk.api:from_env --port 8000           # the desk; its API is described at /docs
    python -m desk worker                                     # needs the Databricks CLI
    python -m desk add-user cleo clerk                        # prints a token once

Files go to `data/desk`, or to `DESK_HOME`. `ERP_URL` and `ERP_TOKEN` point it at another ERP.

## Where things are

| Path | What |
|---|---|
| `src/desk/extract` | Text or scan routing, model calls, grounding, comparing two readers |
| `src/desk/assess.py` | Settles disputes with evidence |
| `src/desk/matching.py`, `policy.py` | Finds the ERP records; the 17 rules |
| `src/desk/erp` | Mock ERP with faults, and a client that never posts twice |
| `src/desk/workflow` | Database, states, worker, outbox, roles, audit log |
| `src/desk/api.py`, `web` | The HTTP API and the review desk |
| `src/desk/synth` | Invoice generator and labels |
| `src/desk/evals` | Scoring and reports |
