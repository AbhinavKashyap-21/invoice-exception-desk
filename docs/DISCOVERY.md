# Discovery memo (example)

What I would hand a customer after the first week: the problem in their words, what I would build, what it depends on
and how we would know it works. **The customer here is made up**, a distributor with 5,000 supplier invoices a month.
Every figure marked *ask* is a placeholder for a number only they can give.

## The problem

Five clerks open each invoice, find the purchase order, check price and quantity, and type it into the ERP. Most invoices
are fine, so most of that time finds nothing. The costly ones are easy to miss when rushed: a changed bank account, an
invoice sent twice, goods billed but never received.

## What to ask first

| Question | Why it decides something |
|---|---|
| What share of invoices comes with a purchase order? | Without one there is nothing to match. Below about half, start with a different project. |
| How many are scans or photos? | Scans cost about four times as much to read and need a person more often |
| When did you last pay a wrong or fake invoice? How was it found? | Sets what "wrong approval" costs, and which rule matters most |
| Who may approve what, today? | Becomes the roles and limits. Do not invent new ones. |
| Can the ERP take a unique key with each posting? | Without that, a retry can post twice, and we need another guard |
| How often do vendors truly change bank accounts? | Each one goes to a manager. Often means a separate process for vendor changes. |
| May invoice images leave your network, and to which region? | Decides where the models run |
| What do clerks do when the system says no? | If they work around it today, they will work around this |

## What I would build

A desk that reads each invoice, checks it against the ERP, approves the clean ones and shows a person the rest with the
reason. The model only reads. Ordinary code decides, so every decision can be explained to an auditor.
[System design](SYSTEM_DESIGN.md).

**Left out on purpose:** paying vendors, changing vendor records, answering vendor emails, rejecting anything
automatically.

## How we would know it works

Agreed before building, measured on the customer's own invoices during [the rollout](ROLLOUT.md):

| Measure | Target |
|---|---|
| Invoices approved automatically that should not have been | 0, on at least 300 invoices with a real problem |
| Clean invoices approved without a person | at least 70% |
| Clerk time on an invoice that needs review | under 4 minutes (*ask* what it is now) |
| Postings made twice | 0 |

## What the prototype shows, and what it does not

On synthetic invoices it approved none of 40 problem invoices and 27 of 30 clean ones. A test with invoices written to
fool the reader first got 8 of 36 through; after the fix, none of 62. Damaged scans went to people, not through.

It does **not** show how well it reads *your* invoices. Synthetic ones are tidier than real ones. That is why the first
step is 200 of your past invoices, not a contract for the whole thing.

## Risks to settle early

| Risk | First step |
|---|---|
| Real layouts are read worse | Test on 200 past invoices before anything is built around it |
| ERP access takes months | Ask for read access in week one; shadow mode needs nothing more |
| Clerks fear for their jobs | Name one as the product's owner, and decide with them what the saved time is for |
| Vendor records are out of date | Many `BANK_CHANGED` flags in the first week will show it. Clean the records first. |

The value depends on their numbers: [ROI sheet](roi.xlsx).
