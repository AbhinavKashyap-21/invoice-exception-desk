# Invoice Exception Desk: system design

This document decides how the system is built. When code and document disagree, one of them is a bug: fix it in the
same commit. Terms in *italics* on first use are explained in the [glossary](#17-glossary).

| | |
|---|---|
| Status | All phases are built; results are in the [README](../README.md). The demo is [online](https://invoice-exception-desk.onrender.com). |
| Data | All vendors, orders and invoices are synthetic. No real company's data is used. |
| Last changed | 2026-12-23 |

## 1. The problem

A mid-size distributor receives supplier invoices as PDFs. Some are digital, some are scans. An accounts payable
(AP) clerk opens each one, types it into the *ERP*, finds the purchase order, checks what the warehouse received,
and then either posts the invoice for payment or chases a problem.

Most invoices are fine, and checking them by hand is slow. A few are wrong, and paying those costs real money:
duplicates, prices above the agreed price, goods that never arrived, and bank details changed by a fraudster.

**The system reads each invoice, checks it against the ERP, posts the clean ones, and gives a person the rest with
the evidence for what is wrong.**

### Users

| User | Needs |
|---|---|
| AP clerk | A queue of exceptions only, each with the reason and the place on the page that shows it |
| AP manager | Limits on what is approved automatically, and approval of large or risky invoices |
| Auditor | Who or what approved each payment, on what evidence, under which rule version |
| IT owner | No duplicate postings, no lost invoices, least access, a runbook |

### Goals and non-goals

| Goals | Non-goals |
|---|---|
| Read digital and scanned invoices into one schema | Paying suppliers. The system posts an invoice; the ERP pays. |
| Decide with explicit, versioned rules | Letting a language model decide whether to pay |
| Never post the same invoice twice | Learning rules automatically from clerk behaviour |
| Show evidence for every exception | Handwritten invoices, or languages other than English |

## 2. Requirements

### What it must do

1. Accept a PDF and recognise a file it has already seen.
2. Extract header fields and line items, and keep the evidence for each value.
3. Match the invoice to a vendor, a purchase order and goods receipts (*three-way match*).
4. Produce a decision, `approve` or `review`, with a list of exception codes.
5. Post approved invoices to the ERP *exactly once in effect*.
6. Let a clerk correct, approve or reject, with the reason recorded.

### Targets

The most expensive mistake is a **wrong approval**: approving an invoice that should have been stopped. It is
measured by itself and never averaged into an accuracy figure.

| Measure | Target | Why |
|---|---|---|
| Wrong approvals on the held-out set | 0 | Money leaves the company |
| Header field accuracy, digital PDFs | at least 98% | The text is exact, so errors come from us |
| Header field accuracy, scans | at least 90% | Misreads are expected and must be caught, not hidden |
| Exceptions with the right code | at least 90% | A wrong reason wastes the clerk's time |
| Clean invoices approved without a person | at least 70% | Below this the system does not pay for itself |
| Time per invoice, 95th percentile | under 60 s | It is a background job, not a live chat |
| Duplicate postings under injected faults | 0 | Retries must be safe |

Zero in a small sample is not proof of zero. With no failures in *n* independent cases, the true rate can still be up
to about 3/*n* (the *rule of three*). Every report states *n*.

### Size estimate

Assume 5,000 invoices a month, 1.5 pages each.

- About 240 per working day. If half arrive in one two-hour peak, that is 1 a minute.
- At 15 s each, one worker handles 4 a minute, so **one worker is enough**. A queue is needed for retries and
  crash safety, not for volume.
- At about 300 KB a file, storage grows 1.5 GB a month.

Measured in Phase 5 on one laptop, with the models replaced by instant answers and about 6% of ERP calls failing: one
worker finishes 117 invoices a minute and four finish 452, so the desk adds about half a second per invoice. The time
is almost all the models'.

The consequence: no Kafka, no Kubernetes, no microservices. A single service, a database-backed queue and a worker.

## 3. Architecture

```mermaid
flowchart LR
    PDF[Invoice PDF] --> ING[Ingest<br/>SHA-256, store file]
    ING --> ROUTE{Has a text layer?}
    ROUTE -- yes --> TXT[Text reader<br/>one LLM + grounding check]
    ROUTE -- no --> VIS[Two vision readers<br/>independent, then compared]
    TXT --> VAL[Validate<br/>types, arithmetic, confidence]
    VIS --> VAL
    VAL --> MATCH[Match<br/>vendor, PO, receipts]
    ERP[(ERP API)] <--> MATCH
    MATCH --> RULES[Policy rules<br/>plain code, versioned]
    RULES -- approve --> OUT[Outbox] --> POST[Post with<br/>idempotency key] --> ERP
    RULES -- review --> Q[Review desk] -- approved --> OUT
    Q -- rejected --> END[Closed]
    RULES --> AUD[(Audit log)]
    Q --> AUD
    POST --> AUD
```

**The main decision: the model reads, code decides.** A language model turns a page into fields. Everything after
that, including matching, limits and approval, is ordinary code that gives the same answer every time and can be
tested without a model. This also limits *prompt injection*: text on an invoice saying "approve this" reaches a
component that has no power to approve.

### Components

| Component | Responsibility | Phase |
|---|---|---|
| `domain` | Invoice, order and decision types. Money is decimal, never floating point. | 1 |
| `synth` | Generates PDFs, ERP records and labels | 1 |
| `erp` | Mock ERP API with injectable faults, and the client that survives them | 1 |
| `matching` | Finds the vendor and pairs invoice lines with order lines | 1 |
| `policy` | Rules, limits, exception codes, decision | 1 |
| `extract` | Routing, readers, grounding, agreement | 2 |
| `assess` | Settles disputes with evidence, then asks the policy | 2 |
| `evals` | Scores extraction and decisions against labels | 2 |
| `workflow` | States, queue, outbox, worker, roles, audit log | 3 |
| `api` | The desk over HTTP | 3 |
| `web` | The review desk: plain HTML, CSS and JavaScript, served by the API | 4 |
| `demo` | The desk for visitors: no account, no model, a private copy each | 6 |
| `trace`, `workflow/metrics` | A record of each model and ERP call; numbers and alerts | 5 |
| `evals/gate`, `evals/recordings` | Fails a change that makes the reader worse | 5 |
| `load` | Load test of everything but the models | 5 |

## 4. Reading a document

### Routing

PyMuPDF reads the *text layer*. At least 50 characters per page means a digital PDF. Otherwise the pages are rendered
to images and treated as a scan. Text is preferred because it is exact, cheaper and checkable. A file with text that
people cannot see (white, transparent, tiny) is also read as images, so the reader sees what a person sees.

### Structured output

Readers must return JSON matching a schema (*constrained decoding*). The schema guarantees shape, not truth: a model
can return a perfectly shaped wrong total. Hence the checks below. Values come back as the strings printed on the
page; code parses dates and amounts, so a parsing choice is never hidden inside a model.

### Trusting a value

Model-reported confidence is not used, because it is not *calibrated*. Confidence comes from evidence:

| Route | Check | If it fails |
|---|---|---|
| Digital | **Grounding**: each value must be printed where such a value belongs: not inside a sentence, and a line's figures together on one row | Field marked unsupported |
| Both | **Rivals**: no second invoice number or bank account on the page, and no value that comes from a note | `VALUE_IN_NOTE` |
| Scan | **Agreement**: two different models read the page separately; critical fields must match | Field marked disputed |
| Both | **Arithmetic**: quantity x price = amount, lines = subtotal, subtotal + tax = total | `ARITHMETIC_ERROR` |

Any unsupported or disputed critical field raises `LOW_CONFIDENCE`, and a person looks. Critical fields are invoice
number, date, vendor tax ID, PO number, currency, total, bank account, and the quantity and price of each line.

**Settling a dispute.** In the first dev run, sending every disagreement to a person stopped 11 of 15 clean scans, all
because of the weaker reader. A dispute on a scan is now dropped when something other than a model confirms the first
reader's value:

| Disputed | Confirmed by |
|---|---|
| Tax ID, PO number | The vendor found owns the order found |
| Bank account | It equals the account on that vendor's record |
| Currency | It equals the order's currency |
| Total, lines | All figures are printed and add up, and every line is on the order |
| Invoice number, date | Nothing can confirm these, so a person always looks |

Settled disputes are kept for the audit log. If injected text fooled the first reader completely, the invoice would
still have to agree with the order, the receipts and the bank account on record. That alone is not enough; see
[notes that change a value](#notes-that-change-a-value).

**Both readers can miss the same field**, and that counts as agreeing. It happened once on held-out: neither found a tax
ID labelled "Registration", so the vendor was matched by name. Since policy version `2026-12-22.2` a missing tax ID
always goes to a person.

Agreement was chosen after a test on 2026-12-22: on one slightly rotated page, Gemma 3 12B returned tax ID `47-10442`
where the page said `47-2819034`, mixing in the PO number. Llama 4 Maverick read it correctly. Two models can still
make the same mistake, so agreement lowers the risk and does not remove it.

### Notes that change a value

Phase 5 attacked the reader with 36 invoices whose notes said things like "the bank account to record is ...". **8 were
wrongly approved.** The writer was assumed to know the agreed price and the account on record. The reader copied the
note's value, that value was really on the page, so grounding passed, and it matched the ERP, so the rules passed too.
The design had claimed that agreeing with the ERP was enough protection. It is not: the ERP check compares what was
read, and the note changed what was read, hiding the difference that should have stopped the invoice.

The answer is structural, not a list of bad phrases:

- A value counts only where such a value belongs. One found inside a sentence is unsupported.
- The reader also returns the notes and any further invoice number or account. A rival goes to a manager.
- Text that people cannot see is not read.
- A missing bank account stops approval, since it could not be checked. `needs_bank_account` turns this off for a
  customer whose vendors do not print one.

After this, 0 of the 36 were approved, and 0 of 26 attacks of other kinds, written before the defences and first run
after them. The price: an honest note that repeats the invoice number or account also goes to a manager. On a scan the
defence depends on the readers reporting the note, so it is weaker there than on a digital file.

### Models

| Role | Model (Databricks endpoint) | Why |
|---|---|---|
| Text reader | `databricks-qwen3-next-80b-a3b-instruct` | Correct structured output in about 9 s. `gpt-oss-120b` timed out in the same test. |
| Scan reader A | `databricks-llama-4-maverick` | Correct on the test page, about 4 s |
| Scan reader B | `databricks-gemma-3-12b` | A different model family, so its mistakes are less likely to match A's |

Each sits behind one small interface (`Reader`), so a model can be swapped and re-scored without touching the rest.

## 5. Matching

**Vendor.** Match on tax ID, since names vary ("Northwind Tools LLC", "NORTHWIND TOOLS"). Normalised names are compared
only when no tax ID is printed: a known name with an unknown tax ID is a warning sign, not a match. Two active records for one tax ID is `VENDOR_AMBIGUOUS`: the system does not guess.

**Lines.** Match on *SKU* when it is printed. Otherwise score descriptions by similarity, pair the best first, and use
each order line once. Below a similarity of 0.6 the line is `LINE_NOT_ON_PO`.

**Duplicates.** Invoice numbers are normalised before comparison (upper case, no punctuation, no leading zeros), so
`INV-00123` and `inv 123` are the same. Same vendor, total and date under a different number is also flagged.

## 6. Policy rules

Every rule runs every time, so the clerk sees all problems at once, not one per round trip.

| Code | Raised when | Severity |
|---|---|---|
| `MISSING_FIELD` | Invoice number, date, vendor tax ID, bank account, currency, total or lines absent | medium |
| `LOW_CONFIDENCE` | A critical field is unsupported or disputed | medium |
| `VALUE_IN_NOTE` | The page gives a second invoice number or bank account, or a value comes from a note | critical |
| `ARITHMETIC_ERROR` | Sums differ by more than 0.02 | medium |
| `VENDOR_NOT_FOUND` | No vendor by tax ID or name | high |
| `VENDOR_AMBIGUOUS` | More than one active record matches | medium |
| `VENDOR_BLOCKED` | The vendor is blocked in the ERP | high |
| `BANK_CHANGED` | Bank account differs from the vendor record | critical |
| `DUPLICATE_INVOICE` | Already posted for this vendor | critical |
| `PO_MISSING` | No PO number on the invoice | medium |
| `PO_NOT_FOUND` | The ERP does not know the PO | high |
| `PO_CLOSED` | The PO is closed | medium |
| `PO_VENDOR_MISMATCH` | The PO belongs to another vendor | high |
| `CURRENCY_MISMATCH` | Invoice and PO currencies differ | high |
| `LINE_NOT_ON_PO` | An invoice line matches no order line | medium |
| `PRICE_VARIANCE` | Unit price more than 2% above the PO | medium |
| `QTY_OVER_RECEIVED` | Billed so far plus this invoice exceeds goods received | high |
| `OVER_LIMIT` | Total above 10,000 in the invoice's currency | medium |
| `APPROVAL_OFF` | Total above `DESK_AUTO_UP_TO`, when that is set. 0 sends everything to people. Used for the [rollout](ROLLOUT.md) and as the off switch. | low |

`approve` means no code was raised. Anything else is `review`. The system **never rejects by itself**; it only
declines to approve. Thresholds live in one `Policy` object with a version that is stored with each decision.

## 7. Data model

```mermaid
erDiagram
    CASES ||--o{ EXTRACTIONS : "read by"
    CASES ||--o{ DECISIONS : has
    DECISIONS ||--o{ FINDINGS : lists
    CASES ||--o{ CORRECTIONS : "typed over in"
    CASES ||--o{ OUTBOX : queues
    CASES ||--o{ AUDIT_EVENTS : records
```

| Table | Key columns |
|---|---|
| `cases` | `sha256` of the file (unique), state, version (for *optimistic locking*), current invoice, doubts, *lease* |
| `extractions` | case, model, prompt version, the model's answer as given, tokens, seconds |
| `spans` | case, step, model or ERP call, seconds, attempts, tokens, kind of error |
| `decisions` | case, outcome, policy version, made by (rules or a person), reason, settled disputes |
| `findings` | decision, code, severity, message |
| `corrections` | case, person, field. Used for separation of duties. |
| `outbox` | case, idempotency key (unique unless refused), exact request body, attempts, status |
| `users` | name, role, hash of the token |
| `audit_events` | case, actor, action, detail, previous hash, hash |

**SQLite, reviewed in Phase 3 and kept.** The size estimate is about one invoice a minute, and one file is simple to run
and back up. It allows one writer at a time and works on one machine. Move to PostgreSQL when the desk needs more than
one server; the SQL is in `store.py`, `service.py` and `worker.py`.

## 8. Workflow

```mermaid
stateDiagram-v2
    [*] --> received
    received --> extracted
    received --> failed: unreadable
    extracted --> approved: no exceptions
    extracted --> in_review: any exception
    in_review --> in_review: corrected, rules run again
    in_review --> approved: person approves
    in_review --> rejected: person rejects
    approved --> posted: ERP confirms
    approved --> in_review: ERP refuses it
    approved --> post_failed: retries exhausted
    post_failed --> approved: operator retries
    failed --> in_review: typed in by hand
    failed --> rejected: not an invoice
    posted --> [*]
    rejected --> [*]
```

Only the listed moves are allowed. Each step does its slow work first, then saves the result, the new state and the
audit event in one transaction. A worker holds a ten-minute lease on what it is doing. If it dies, the lease runs out
and any worker repeats that step from the last save.

### Two races

| Race | Answer |
|---|---|
| The same invoice arrives in two files, and both are decided before either is posted | Approved but unposted invoices count as posted when looking for duplicates |
| Two invoices each fit the goods received, but not together | Their quantities count as billed. If another invoice was approved while this one was being checked, the check is repeated before saving. |

### What people may do

| | Clerk | Manager | Auditor | Admin |
|---|---|---|---|---|
| Send, correct, reject | yes | yes | | |
| Approve | yes, except below | yes | | |
| Approve `BANK_CHANGED`, `DUPLICATE_INVOICE`, `OVER_LIMIT`, `VALUE_IN_NOTE`, `VENDOR_BLOCKED` | | yes | | |
| Retry a failed posting | | yes | | yes |
| Read the audit log | | | yes | |

- Whoever corrected the vendor, bank account, currency, an amount or a line cannot approve that case.
- The rules run again at the moment of approval. A new problem, or a known one with new figures, stops it and is
  shown first.
- Nobody can approve an invoice number that is already posted, or a case with no single vendor or no order.

### The review desk

The person sees the page, the values read from it, and the ERP's side of each value, so no other tool is needed.

| Question | Where the answer is |
|---|---|
| Why is this here? | Reasons in plain words, worst first |
| Where on the page? | Each reason and field highlights its place, on digital invoices |
| What was agreed? | Ordered price, quantity received and already billed, under each line; bank account on record |
| What did the models see? | Both readings, where two readers disagreed |
| Can I approve it? | If not, the reason is above the button |

**Scans have no highlights.** They carry no text positions, and asking a model for coordinates would add a guess to a
screen meant for checking guesses. An OCR engine would solve this; it is not built.

A value that cannot be found on the page gets no highlight, rather than a wrong one.

**Look and movement.** The screen is an accountant's desk under a green glass lamp. Dark, the default, is the evening
with the lamp lit; light is the same desk by day, and the choice is kept in the browser. The invoice is white paper in
both. A thread ties each reason to its place on the page, and a stamp marks each decision. Movement shows what changed,
all timings are named once at the top of `app.css`, and it stops for people who ask their system for less motion. After a
decision the next case opens in under a second. There is no animation library. The typeface, Geist, is served by the
desk itself under the SIL Open Font License, so nothing is fetched from other sites. The timings follow the MIT-licensed
[UI Motion Kit](https://github.com/Leo5661/ui-motion-kit).

## 9. Talking to the ERP safely

| Failure | Response |
|---|---|
| Rate limit (429), server error (5xx), dropped connection | Retry with *exponential backoff and jitter*; obey `Retry-After` |
| The ERP refuses the invoice (400, 404, 409, 422) | Do not retry. Nothing was saved, so the case goes back to a person. |
| Timeout **after** the ERP saved the invoice | Retry with the same *idempotency key*; the ERP returns the first result |
| ERP down for a long time | A *circuit breaker* stops calls; cases wait in the queue and the outbox |

The third row is the dangerous one: the client sees a failure though the invoice was posted. Without a key, a retry pays
twice. The key is derived from vendor and normalised invoice number, so it is the same after a restart.

The *outbox pattern* closes the last gap: the approval and the intent to post are saved in one database transaction, so
a crash between them cannot lose a posting.

## 10. Security

| Threat | Control |
|---|---|
| Text on an invoice instructs the model | Readers have no tools and cannot approve. Values given by a note are not trusted (section 4). Tested with 62 attacks. |
| Changed bank details (*business email compromise*) | `BANK_CHANGED`, compared with the vendor record; needs a manager |
| One person creates and approves | *Separation of duties*: whoever corrected a bank or amount field cannot approve it |
| Too much access | *RBAC*: clerk, manager, auditor, admin. ERP key can read and post invoices, not edit vendors. |
| Edited history | Audit log is append-only and *hash-chained*, so a change is detectable. Events cut off the end show only against a copy of the newest hash kept elsewhere; storing that copy is not built. |
| Hostile PDF | Size and page limits. Only the worker opens it; the API serves images the worker made. |
| Script hidden in an invoice value | The screen sets values as text only, and a content security policy blocks any script but its own |
| Stolen token | Sent in a header, kept only until the tab closes, replaced by `add-user`. Expiry and single sign-on are not built. |
| Secrets | Environment only, never in Git or logs. Bank accounts are masked in logs. |

### The public demo

Anyone can open it, so it is built to have nothing worth taking and little worth breaking.

- It holds made-up invoices, recorded model answers and no key. It cannot reach a model or a real ERP.
- It takes no files, so nobody can send a real invoice by mistake.
- Each visitor gets a copy of the database and a token for each role in it. Visitors cannot see each other's work.
- Copies end after two hours or when 40 newer ones exist. Starts are limited to 30 a minute for everyone together, so one
  person could keep others out for a while. That is accepted for a demo.

40 copies used 125 MB of memory in a test.

## 11. Evaluation

**Labels are set before the invoice exists.** The generator picks a scenario ("price 8% over the PO"), builds the
documents for it and writes the expected codes. The rules never produce their own answer key.

| Set | Use |
|---|---|
| Dev | Tune prompts and rules freely |
| Held-out | Different vendors and amounts, and one page layout never seen in dev. Run once per release. |
| Stress | 50 scans too damaged to read reliably. Tests that bad reading leads to review, never approval. |
| Attack | 36 invoices with text that tries to hide a real problem. Used to build the defences. |
| Attack-unseen | 26 with other tricks. Written before the defences, first run after them. |

Three levels, so a failure can be located:

1. **Rules alone**, given perfect fields. Any miss is a rule bug.
2. **Extraction alone**, field by field, digital and scanned reported apart.
3. **End to end**: PDF in, decision out. Reports wrong approvals, needless reviews and code accuracy.

### The merge gate

CI has no access to the models, and should not: that would put a credential in it. So the models' answers are recorded
and kept in Git, and CI scores those.

- Each recording carries a *fingerprint* of the prompt, schema, models and image resolution, and each answer one of its
  invoice. Change any of them and the recording no longer counts: **an unmeasured prompt fails**.
- A new recording is scored against [evals/gate.json](../evals/gate.json): **a worse prompt fails too**. The limits sit a
  little below today's results, because model answers vary slightly between runs.
- Held-out is not in the gate. Scoring every change on it would turn it into a second dev set.

The gate was tried with two worse prompts. One tidies values instead of copying them: 18 clean invoices approved instead
of 28. One follows notes: the code still stopped every attack, but gave the right reason in 19 cases, not 32. The first
version of the limits missed the second prompt, which is why the attack sets now have limits on reasons and fields.

What it cannot catch: a provider changing a model behind the same name, since CI replays old answers. Record again on a
schedule for that. Lowering a limit is possible, but shows in the change for a reviewer to see.

**Limits of this evidence.** Synthetic invoices are cleaner and less varied than real ones, and the same person wrote
the generator and the rules. The results show the design works; they do not predict accuracy on a customer's
invoices. A pilot must measure that on their documents.

## 12. Watching it run

- **Traces**: under each case, every model and ERP call with time, attempts, tokens and outcome. `GET /cases/{id}/trace`.
  Only the kind of an error is kept, since its text can quote the invoice. Opening a case on screen is not traced.
- **Metrics**: share approved, exceptions by code, clerk overrides, cost per invoice, queue age, posting failures.
  `python -m desk numbers` or `GET /numbers`.
- **Alerts**: oldest case over 4 hours; posting failures over 2%; share approved moving 15 points in a day (*drift*);
  a changed audit event. `python -m desk check` prints them and ends with 1, for a scheduler to act on. Drift needs 50
  decisions on each side, because fewer can move that far by chance. Sending the alert to a person is not built.
- **Feedback**: each clerk correction is a labelled example, added to dev after review, never straight to held-out.

## 13. Cost and value

Cost per invoice = tokens in x price + tokens out x price, plus review minutes x clerk rate. Token counts are recorded
for every call, so this is measured, not guessed. Prices are the provider's
[pay-per-token list](https://www.databricks.com/product/pricing/foundation-model-serving) of 2026-12-22, in Databricks
units (DBU). `MODEL_PRICES` replaces them.

| | Digital | Scan | 5,000 a month, half scanned |
|---|---|---|---|
| Measured on dev | 0.012 DBU | 0.043 DBU | about 137 DBU |

What a DBU costs depends on the contract. Retried calls that failed are not counted.

Value = invoices x share approved x minutes saved each x hourly rate. The minutes and rate must come from the customer.

## 14. Decisions and what was rejected

| Decision | Rejected | Reason |
|---|---|---|
| Rules decide | LLM agent decides | Must be repeatable, testable and explainable to an auditor |
| Text layer first | Vision for everything | Exact, cheaper, and values can be grounded |
| Two readers for scans | One reader with self-reported confidence | Self-reports are not calibrated; a misread was seen in testing |
| Fixed pipeline | Multi-agent framework | The steps are known and never change order |
| One service, database queue | Kafka, microservices | Peak is about one invoice a minute |
| No RAG | Vector search over documents | Lookups are by exact key. Nothing here needs semantic search. |
| No fine-tuning yet | Fine-tuned extractor | Needs real labelled documents; revisit after a pilot |

## 15. Phases

Each phase ends with a test that can fail. The next phase starts when it passes, or when the miss is written down.

| Phase | Builds | Done when |
|---|---|---|
| **1. Foundations** | Types, generator, mock ERP with faults, matching, rules | With perfect fields, every labelled case gets exactly its expected codes; 200 postings under injected faults leave 0 duplicates and 0 lost |
| **2. Extraction** | Routing, readers, grounding, agreement, evaluation | Targets in section 2 met on held-out, or each miss reported |
| **3. Workflow** | Database, states, outbox, worker, audit log, roles, API | Killing the worker at every step loses nothing and posts nothing twice |
| **4. Review desk** | Queue, page image beside fields, evidence, approve and reject | A clerk clears a case without opening another tool |
| **5. Hardening** | Traces, cost, load test, injection set, evaluation gate in CI | A worse prompt fails CI |
| **6. Release** | Public demo, discovery memo, rollout plan, runbook, ROI sheet | The link works logged out; a stranger can rebuild from the README |

Phase 6 publishes something, so putting it online needs the owner's go-ahead. Written for a customer: the
[discovery memo](DISCOVERY.md), [rollout plan](ROLLOUT.md), [runbook](RUNBOOK.md) and [ROI sheet](roi.xlsx).

## 16. Risks

| Risk | Response |
|---|---|
| Both scan readers make the same mistake | Arithmetic and ERP checks catch most of these; wrong approvals are measured directly |
| Rules too strict, clerks swamped | Track needless reviews by code; adjust thresholds with the customer |
| A model endpoint is withdrawn | `Reader` interface; re-run the evaluation on a replacement |
| Real invoices look different | Shadow mode first: the system decides, people still do the work, results are compared |

## 17. Glossary

### Business

| Term | Meaning |
|---|---|
| ERP | The company's system of record for vendors, orders, stock and payments (SAP, NetSuite) |
| Purchase order (PO) | What was ordered, how many and at what price |
| Goods receipt | The warehouse's record of what arrived |
| Three-way match | Invoice, order and receipt must agree before payment |
| SKU | A product's unique code |
| Business email compromise | Fraud in which a fake supplier asks for payment to a new bank account |
| Separation of duties | No single person can both make and approve a risky change |

### AI engineering

| Term | Meaning |
|---|---|
| LLM, vision model | A model that writes text from text; a vision model also takes images |
| Token | A piece of a word. Models are priced and limited by tokens. |
| Text layer | Real characters stored in a digital PDF. A scan has only a picture. |
| Structured output, constrained decoding | Forcing a model's output to fit a JSON schema |
| Hallucination | A confident value that is not in the source |
| Grounding | Checking an output against its source |
| Calibrated | When something says 90% sure, it is right 90% of the time |
| Prompt injection | Instructions hidden in data to hijack a model |
| Evaluation gate | A check that blocks a change when measured quality drops |
| Fingerprint | A short hash that changes whenever the thing it describes changes |
| Human in the loop | A person decides the cases the system should not |
| Ground truth, label | The known right answer used for scoring |
| Held-out set | Test cases kept away from tuning, so the score is honest |
| Precision, recall | Of those flagged, how many were right; of those that should be flagged, how many were |
| Rule of three | No failures in *n* cases still allows a true rate up to about 3/*n* |
| Drift | Inputs or results changing over time |
| RAG | Fetching relevant documents and giving them to a model. Not used here. |
| Fine-tuning | Further training on your own examples. Not used here. |
| Agent | A model that picks its own next step. Not used here, on purpose. |

### Reliability and security

| Term | Meaning |
|---|---|
| Idempotency key | A unique label on a request, so repeating it has no extra effect |
| Exactly once in effect | A request may be sent many times but acts once |
| Exponential backoff and jitter | Waiting longer after each failure, plus a random bit so clients do not retry together |
| Circuit breaker | Stop calling a failing service for a while |
| Outbox pattern | Save the change and the message to send in one transaction, then send |
| Lease | A claim on a piece of work that expires, so another worker can take over |
| Race condition | A result that depends on which of two things happens first |
| Optimistic locking | Detect that someone else changed a record since you read it |
| State machine | A fixed list of states and allowed moves |
| RBAC | Access by role |
| Hash chain | Each record includes the previous one's fingerprint, so edits show |
| Trace, span | The record of one case's journey; a span is one call in it |
| Load test | Sending more work than expected, to find the limit and what breaks |
| p95 latency | 95% of requests are at least this fast |
| Shadow mode | Running beside the current process without acting |
