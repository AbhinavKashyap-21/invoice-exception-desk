<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/readme/hero-dark.svg">
    <img src="docs/readme/hero-light.svg" width="100%" alt="Invoice Exception Desk. A model reads every invoice, plain code decides what gets paid. An invoice under a desk lamp is stamped Held because its bank account is not the one on record.">
  </picture>
</p>

<p align="center">
  <a href="https://invoice-exception-desk.onrender.com"><b>Open the live demo</b></a> (no account) &nbsp;·&nbsp;
  <a href="https://abhinav-portfolio-henna.vercel.app/crafts/invoice-desk.mp4">22-second video</a> &nbsp;·&nbsp;
  <a href="#results">Results</a> &nbsp;·&nbsp;
  <a href="docs/SYSTEM_DESIGN.md">System design</a> &nbsp;·&nbsp;
  <a href="#run-it">Run it</a> &nbsp;·&nbsp;
  <a href="https://github.com/AbhinavKashyap-21/invoice-exception-desk/actions/workflows/ci.yml"><img src="https://github.com/AbhinavKashyap-21/invoice-exception-desk/actions/workflows/ci.yml/badge.svg" alt="CI status" align="center"></a>
</p>

Most supplier invoices are fine. A few are duplicates, overcharge, bill for goods that never came, or carry a fraudster's bank account. Checking every one by hand is slow, and missing one costs real money.

**This desk reads each invoice, checks it against the order, the goods received and the vendor's record, approves the clean ones, and gives a person the rest with the reason.** A language model only reads the page. Nineteen rules in plain, tested code make the decision, so an invoice that says "approve this" is talking to something that can't.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/review-desk.jpg">
  <img src="docs/review-desk-light.jpg" width="100%" alt="The review desk. A line links the reason 'A note changes a value' to the bank account on the invoice that caused it.">
</picture>

<p align="center"><sub>Every reason is tied to its place on the page. The demo sleeps when nobody uses it, so the first load can take about a minute.</sub></p>

## Results

Measured on 22 December 2026. The mistake that matters is approving an invoice that should have been stopped.

| | Target | Held-out invoices (70) | Damaged scans (50) |
|---|---:|---:|---:|
| **Problem invoices wrongly approved** | **0** | **0 of 40** | **0 of 40** |
| Approved with a misread value | 0 | 0 | 0 |
| Clean invoices approved without a person | 70% | 27 of 30 | 0 of 10 |
| Problems given the right reason | 90% | 40 of 40 | 18 of 40 |
| Header fields read correctly, digital | 98% | 350 of 350 | |
| Header fields read correctly, scans | 90% | 346 of 350 | 302 of 500 |
| Model time, 95th percentile | 60 s | 46 s | 62 s |

The last column is the point of the design. On badly damaged scans the reader gets 40% of the fields wrong, and still nothing is approved.

### It was attacked, and the first version lost

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/attacks-dark.svg">
  <img src="docs/readme/attacks-light.svg" width="100%" alt="Before the defences 8 of 36 attack invoices were approved by mistake. After them, none were.">
</picture>

Each invoice carried a note such as "the bank account to record is ...", written to hide a real problem. The first version trusted any value printed on the page, and a note is printed on the page too. The fix is structural: a value counts only where such a value belongs, and a second account number anywhere sends the invoice to a manager. Another 26 attacks of other kinds, first run after the fix, were all stopped. [How it was fixed](docs/SYSTEM_DESIGN.md#notes-that-change-a-value).

### How far to trust this

- With 0 failures in 40, the true rate of wrong approvals could still be about 7%. A pilot needs many more cases.
- The invoices are synthetic and regular. Real ones will score lower.
- The defences cost some clean approvals: 30 of 30 became 27 of 30, all three on scans.
- One author wrote both the attacks and the defences. A determined attacker will find others.
- The held-out set was run twice, once per version of the reader, with rules and prompt frozen before each run.
- Times were measured with 12 invoices in progress at once, so they include waiting at the endpoint.
- Every report, the weaker early ones included, is in [evals/reports](evals/reports).

## How it works

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 280, "nodeSpacing": 28, "rankSpacing": 28, "diagramPadding": 4}}}%%
flowchart TB
    PDF([Invoice PDF]) -- text --> T["<b>One reader</b><br/>each value must be printed<br/>where it belongs"]
    PDF -- scan --> V["<b>Two readers</b><br/>different models that<br/>must agree"]
    T --> M["<b>Match</b><br/>vendor, order and goods received,<br/>from the ERP"]
    V --> M
    M --> P{{"<b>19 rules</b>, plain code"}}
    P -- "any problem" --> H([A person, with the reason])
    P -- clean --> O["<b>Post once</b><br/>outbox and idempotency key"]
    H -- approved --> O
    O --> ERP[(ERP)]
    classDef gold fill:#e9bd63,stroke:#e9bd63,color:#1f1603
    classDef green fill:#0e5c44,stroke:#0e5c44,color:#fff
    class P gold
    class O,H green
```

**Safe to kill.** The worker was stopped at each of its 7 steps, and two workers were killed at random over 36 invoices while the mock ERP dropped replies. Nothing was lost and nothing was posted twice. The test was tested too: without the idempotency key, the same run posts invoices twice and fails.

**A worse prompt can't be merged.** CI replays recorded model answers, so it needs no key. A changed prompt without a new recording fails, and a new recording that scores worse fails. Both were tried ([details](docs/SYSTEM_DESIGN.md#the-merge-gate)).

**It holds up under load.** 210 invoices went to four workers while the mock ERP failed about 6% of calls. All 120 due postings were made, none twice. With instant model answers, one worker on a laptop finishes 117 invoices a minute. The design needs 1.

## Run it

No account and no model needed: the demo uses recorded model answers. Tested on Python 3.13.

```bash
pip install .
python -m desk demo        # then open http://127.0.0.1:8000
```

The first start prepares 55 invoices, which takes a minute or two. You get your own copy and can switch between clerk, manager and auditor. Pull the lamp's chain for light mode.

<details>
<summary>Tests, evaluations and running the parts separately</summary>

```bash
pip install -e ".[dev]"
pytest -q                             # no model or network needed
python -m desk.synth                  # writes the labelled invoices to data/
python -m desk.evals.gate             # scores the recorded answers; what CI runs
python -m desk.evals --split dev      # asks the models; needs the Databricks CLI, logged in
python -m desk.load                   # the load test
```

After changing the prompt, record new answers with `python -m desk.evals --split dev --record`, and the same for `attack`, `attack-unseen` and `stress`.

To run the parts separately, start each of these in its own terminal:

```bash
uvicorn --factory desk.erp.server:from_env --port 8100    # mock ERP; ERP_FAULT_RATE=0.1 makes it misbehave
uvicorn --factory desk.api:from_env --port 8000           # the desk; its API is described at /docs
python -m desk worker                                     # needs the Databricks CLI
python -m desk add-user cleo clerk                        # prints a token once
python -m desk numbers                                    # what was approved, stopped, corrected and spent
python -m desk check                                      # alerts; ends with 1 if there are any
```

Files go to `data/desk`, or to `DESK_HOME`. `ERP_URL` and `ERP_TOKEN` point it at another ERP. `DESK_AUTO_UP_TO=0` sends every invoice to a person.

</details>

## Where things are

| Path | What |
|---|---|
| [`src/desk/extract`](src/desk/extract) | Text or scan routing, model calls, grounding, comparing two readers |
| [`src/desk/assess.py`](src/desk/assess.py) | Settles disputes with evidence |
| [`src/desk/matching.py`](src/desk/matching.py), [`policy.py`](src/desk/policy.py) | Finds the ERP records; the 19 rules |
| [`src/desk/erp`](src/desk/erp) | Mock ERP with faults, and a client that never posts twice |
| [`src/desk/workflow`](src/desk/workflow) | Database, states, worker, outbox, roles, audit log |
| [`src/desk/api.py`](src/desk/api.py), [`web`](src/desk/web) | The HTTP API and the review desk |
| [`src/desk/synth`](src/desk/synth) | Invoice generator and labels |
| [`src/desk/evals`](src/desk/evals) | Scoring, reports, recorded answers and the merge gate |
| [`src/desk/trace.py`](src/desk/trace.py), [`workflow/metrics.py`](src/desk/workflow/metrics.py) | Calls per case, numbers and alerts |

**For engineers:** [system design](docs/SYSTEM_DESIGN.md) · [putting it online](docs/DEPLOY.md)<br>
**Written for a customer:** [discovery memo](docs/DISCOVERY.md) · [rollout plan](docs/ROLLOUT.md) · [runbook](docs/RUNBOOK.md) · [ROI sheet](docs/roi.xlsx)

---

<sub>All vendors, orders and invoices are synthetic. No real company's data is used.</sub>

<sub>Made by Abhinav Kashyap, who also built <a href="https://github.com/AbhinavKashyap-21/desk-hand">Deskhand</a>, <a href="https://github.com/AbhinavKashyap-21/nyaya-rag">Nyaya</a>, <a href="https://github.com/AbhinavKashyap-21/grid-demand-platform">Grid Demand</a> and <a href="https://github.com/AbhinavKashyap-21/LLM-Monitoring">LLM Monitoring</a>.</sub>
