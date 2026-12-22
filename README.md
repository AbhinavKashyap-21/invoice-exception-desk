# Invoice Exception Desk

Reads supplier invoices, checks them against the ERP, approves the clean ones and sends the rest to a person with
the reason. A language model reads the page; plain, tested code makes the decision.

Start with the [system design](docs/SYSTEM_DESIGN.md). It covers the architecture, the rejected options, the phases and
a glossary of the technical terms.

**Status:** phases 1 and 2 of 6 are built. It reads, checks and decides from the command line. There is no database,
review screen or deployment yet. All data is synthetic.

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
- The rules were frozen before the held-out set was run, once. Dev results and the weaker first dev run are in
  [evals/reports](evals/reports).
- Times were measured with 12 invoices in progress at once, so they include waiting at the endpoint.

## Run it

    pip install -e ".[dev]"
    python -m desk.synth                  # writes the labelled invoices to data/
    pytest -q                             # no model or network needed
    python -m desk.evals --split dev      # needs the Databricks CLI, logged in

To use the mock ERP by itself, with 10% of each fault: set `ERP_FAULT_RATE=0.1`, then
`uvicorn --factory desk.erp.server:from_env`.

## Where things are

| Path | What |
|---|---|
| `src/desk/extract` | Text or scan routing, model calls, grounding, comparing two readers |
| `src/desk/assess.py` | Settles disputes with evidence |
| `src/desk/matching.py`, `policy.py` | Finds the ERP records; the 17 rules |
| `src/desk/erp` | Mock ERP with faults, and a client that never posts twice |
| `src/desk/synth` | Invoice generator and labels |
| `src/desk/evals` | Scoring and reports |
