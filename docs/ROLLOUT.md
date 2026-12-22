# Rollout plan

Trust is earned one step at a time. Each step has a test that can fail, and one setting takes it back.

| Step | How long | What the desk does | Setting |
|---|---|---|---|
| 1. Past invoices | 1 week | Reads 200 old invoices whose outcome is known. Touches nothing. | - |
| 2. Shadow | 4 weeks or more | Reads every new invoice. People work as before, then record the same outcome in the desk. The ERP key can only read. | `DESK_AUTO_UP_TO=0` |
| 3. Assist | 2 weeks | People work in the desk. It shows the problems; they approve everything. | `DESK_AUTO_UP_TO=0` |
| 4. Small amounts | 4 weeks | Approves clean invoices up to 500 | `DESK_AUTO_UP_TO=500` |
| 5. Normal | from then on | Approves clean invoices up to the usual limit of 10,000 | unset |

In step 2 an approval in the desk would try to post. Point `ERP_URL` at a proxy or test system that answers reads from
the real ERP and accepts postings without passing them on. That proxy is part of the integration work and is not in
this repository.

## When to move on

| From | Go on when | Otherwise |
|---|---|---|
| 1 to 2 | Header fields 98% right on digital files and 90% on scans | Fix the reading first; add the failures to the dev set |
| 2 to 3 | At least **300 invoices with a real problem** seen and none that the rules would have approved. At least 70% of clean ones would pass. | Every miss becomes a rule or a test, and the count starts again |
| 3 to 4 | A clerk settles a case in under 4 minutes, without opening the ERP. No posting made twice. | Watch two clerks work for an hour; fix the screen |
| 4 to 5 | 4 weeks without a wrong approval. A person rechecks 1 in 10 automatic approvals. | Back to step 3 |

**Why 300.** With no failures in *n* cases, the true rate can still be about 3/*n*. After 300 it is likely below 1%. If one
invoice in seven has a problem, 300 takes about 2,100 invoices, two weeks at 5,000 a month. If one in fifty does, it takes
three months: then collect old problem invoices instead of waiting.

`python -m desk numbers` counts this under `held_though_clean`: `held` is what the rules would have approved, `settled` is
how many of those a person has finished, and `would_be_wrong` is how many the person corrected or rejected.

## Going back

Set `DESK_AUTO_UP_TO=0` for the worker and the API, and restart both. From then on people approve everything. Nothing is lost: cases already
approved still post, and the queue keeps working. Go back at once if

- one invoice is approved that should not have been,
- anything is posted twice, or
- `python -m desk check` reports a changed audit event.

## People

- **Before step 2:** an hour with all the clerks. Show five invoices it got wrong as well as five it got right.
- **Steps 2 and 3:** fifteen minutes a week on the cases they disagreed with. That is where new rules come from.
- **From step 4:** one clerk owns the rules list and signs off each change to it.
