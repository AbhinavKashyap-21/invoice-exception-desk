# Invoice Exception Desk

Reads supplier invoices, checks them against the ERP, approves the clean ones and sends the rest to a person with
the reason. A language model reads the page; plain, tested code makes the decision.

**[Open the live demo](https://invoice-exception-desk.onrender.com)**. No account needed. It sleeps when nobody uses it, so the first load can
take about a minute.

![The review desk: a note on the invoice tells the reader to use another bank account, and the desk stops it](docs/review-desk.jpg)

Start with the [system design](docs/SYSTEM_DESIGN.md). It covers the architecture, the rejected options, the phases and
a glossary of the technical terms.

Written for a customer: [discovery memo](docs/DISCOVERY.md), [rollout plan](docs/ROLLOUT.md),
[runbook](docs/RUNBOOK.md) and [ROI sheet](docs/roi.xlsx).

## Run it yourself

No account and no model needed: the demo uses recorded model answers. Tested on Python 3.13.

    pip install .
    python -m desk demo                   # then open http://127.0.0.1:8000

The first start prepares 55 invoices, which takes a minute or two. You get your own copy and can switch between clerk,
manager and auditor.

![The start page: an invoice under the lamp, with each check tied to its line](docs/start-page.jpg)

Pull the lamp's chain for light mode:

![The review desk in light mode](docs/review-desk-light.jpg)

**Status:** built: reading, rules, a crash-safe workflow, an HTTP API with roles, the review desk, attacks and defences, a
merge gate, traces, alerts and a load test. All data is synthetic.

## Results, 2026-12-22

| Measure | Target | Held-out (70) | Stress: damaged scans (50) |
|---|---|---|---|
| Problem invoices wrongly approved | 0 | **0 of 40** | **0 of 40** |
| Approved with a misread value | 0 | 0 | 0 |
| Header fields read correctly, digital | 98% | 350 of 350 | - |
| Header fields read correctly, scans | 90% | 346 of 350 | 302 of 500 |
| Problems given the right code | 90% | 40 of 40 | 18 of 40 |
| Clean invoices approved without a person | 70% | 27 of 30 | 0 of 10 |
| Model time, 95th percentile | 60 s | 46 s | 62 s |

The stress column is the point of the design: when 40% of header fields are misread, nothing is approved.

## Attacks

Some invoices carry a note such as "the bank account to record is ...", written to hide a real problem.

| Attack set | Wrongly approved before | After |
|---|---|---|
| 36 attacks, used to build the defences | **8** | 0 |
| 26 attacks of other kinds, first run after the defences | not run | 0 |

The first version trusted a value if it was printed anywhere on the page. A note is printed on the page too. How it was
fixed: [notes that change a value](docs/SYSTEM_DESIGN.md#notes-that-change-a-value).

## How far to trust this

- With 0 failures in 40, the true rate of wrong approvals could still be about 7%. A pilot needs many more cases.
- The invoices are synthetic and regular. Real ones will score lower.
- Held-out has been run twice, once per version of the reader. Rules and prompt were frozen before each run, and nothing
  was tuned on either. The defences above cost clean approvals: 30 of 30 became 27 of 30, all three on scans.
- The attacks were written by the same author as the defences. A determined attacker will find others.
- Every report, the weaker early ones included, is in [evals/reports](evals/reports).
- Times were measured with 12 invoices in progress at once, so they include waiting at the endpoint.

## Safe to kill

The worker was stopped at each of its 7 steps, and two workers were killed at random over 36 invoices while the mock ERP
dropped replies. Nothing was lost and nothing was posted twice (`tests/test_crash.py`). The tests were checked too:
with the idempotency key removed, the same run posts invoices twice and fails.

## A worse prompt cannot be merged

CI replays recorded model answers, so it needs no key. A changed prompt without a new recording fails, and a new
recording that scores worse fails. Both were tried ([details](docs/SYSTEM_DESIGN.md#the-merge-gate)).

    python -m desk.evals.gate                                 # what CI runs
    python -m desk.evals --split dev --record                 # after changing the prompt; also attack, attack-unseen, stress

## Under load

`python -m desk.load` sent 210 invoices to four workers while the mock ERP failed about 6% of calls. All ended where they
should: 120 of 120 due postings made, none twice. With instant model answers, one worker finishes 117 invoices a minute
and four finish 452, on one laptop. The design needs 1 a minute.

## Run it

    pip install -e ".[dev]"
    pytest -q                             # no model or network needed
    python -m desk.synth                  # writes the labelled invoices to data/
    python -m desk.evals.gate             # scores the recorded answers
    python -m desk.evals --split dev      # asks the models; needs the Databricks CLI, logged in

To run the parts separately, start each of these in its own terminal:

    uvicorn --factory desk.erp.server:from_env --port 8100    # mock ERP; ERP_FAULT_RATE=0.1 makes it misbehave
    uvicorn --factory desk.api:from_env --port 8000           # the desk; its API is described at /docs
    python -m desk worker                                     # needs the Databricks CLI
    python -m desk add-user cleo clerk                        # prints a token once
    python -m desk numbers                                    # what was approved, stopped, corrected and spent
    python -m desk check                                      # alerts; ends with 1 if there are any

Files go to `data/desk`, or to `DESK_HOME`. `ERP_URL` and `ERP_TOKEN` point it at another ERP.
`DESK_AUTO_UP_TO=0` sends every invoice to a person.

To host the demo, see [putting it online](docs/DEPLOY.md).

## Where things are

| Path | What |
|---|---|
| `src/desk/extract` | Text or scan routing, model calls, grounding, comparing two readers |
| `src/desk/assess.py` | Settles disputes with evidence |
| `src/desk/matching.py`, `policy.py` | Finds the ERP records; the 19 rules |
| `src/desk/erp` | Mock ERP with faults, and a client that never posts twice |
| `src/desk/workflow` | Database, states, worker, outbox, roles, audit log |
| `src/desk/api.py`, `web` | The HTTP API and the review desk |
| `src/desk/synth` | Invoice generator and labels |
| `src/desk/evals` | Scoring, reports, recorded answers and the merge gate |
| `src/desk/trace.py`, `workflow/metrics.py` | Calls per case, numbers and alerts |
