# Runbook

For whoever is called when the desk misbehaves. **When in doubt, stop automatic approval first and look second:** set
`DESK_AUTO_UP_TO=0` for the worker and the API, and restart both. People can go on working.

## What runs

| Part | Start | If it stops |
|---|---|---|
| Screen and API | `uvicorn --factory desk.api:from_env --port 8000` | People cannot work. Nothing is lost. |
| Worker, one or more | `python -m desk worker` | Invoices wait. Nothing is lost. |
| Check, every 10 minutes | `python -m desk check` | Nobody is warned |

Everything lives in `DESK_HOME`: `desk.db` and `files/`. `/health` answers while the API can reach its database.
Restarting either part at any moment is safe.

## Alerts

`python -m desk check` prints these and ends with 1.

| It says | Likely cause | Do |
|---|---|---|
| `case N has been open for H hours (received)` | Worker stopped, or the models cannot be reached | Is the worker running? Its log names the error. A case tries 4 times, then goes to people as "Not readable". |
| `... (in_review)` or `(failed)` | People are behind, or it is a weekend | Tell the team lead. Sort by reason: one cause often explains many. |
| `... (extracted)` or `(approved)` | The ERP cannot be reached | See below |
| `... (post_failed)` | The ERP failed 8 times | See below |
| `N of M postings failed` | The ERP refused them, or is down | Read `problem` on the case. "Refused" cases are back with people already. |
| `the rules approved X%, against Y%` | A new vendor layout, a changed model, or a change in the ERP | Compare `codes` in `python -m desk numbers --days 1` with `--days 7`. One code that jumped is the clue. |
| `audit event N was changed` | Someone edited the database | Stop approval. Copy `desk.db` before touching it. This is a security incident, not a bug. |

## Common cases

**The ERP is down.** Do nothing. Calls pause after three failures and try again each minute. Cases wait and post when it is
back. Those marked "Not posted": a manager or admin presses *Post again*. It sends the same key, so a posting that did go
through is not repeated.

**A worker was killed.** Its case is picked up by another worker when the lease ends, within 10 minutes.

**An invoice was approved that should not have been.** Stop approval. Stop the payment in the ERP. Then read the case's
history and `GET /cases/N/trace`, and look at what each model read (`extractions`). Add the invoice to the dev set with its
right answer *before* fixing anything, so the fix is proven.

**The model provider changes or withdraws a model.** Put the new name in `extract/reader.py` and record again:

    python -m desk.evals --split dev --record        # and attack, attack-unseen, stress
    python -m desk.evals.gate

If the gate fails, do not ship it. Set `DESK_AUTO_UP_TO=0` until a model passes. Run the recording monthly even without a
change: a provider can alter a model behind the same name, and CI cannot see that.

**Someone leaves, or a token leaks.** `python -m desk add-user NAME ROLE` replaces the token at once. There is no command to
delete a person yet; replacing the token and not handing it on has the same effect.

## Backups

    python -c "import sqlite3,sys; sqlite3.connect(sys.argv[1]).backup(sqlite3.connect(sys.argv[2]))" DESK_HOME/desk.db backup.db

Then copy `files/`. This is safe while the desk runs; copying `desk.db` by hand is not. Keep the newest hash from
`GET /audit/check` with the backup: it is the only proof that nothing was cut off the end of the audit log.

After restoring an old backup, cases posted since then will be sent to the ERP again. The key stops a second posting **only if
the ERP still remembers it**. Ask how long it keeps keys, and set `DESK_AUTO_UP_TO=0` until the two agree.

## Not covered

No alert is sent to anyone: have your scheduler do that. Tokens do not expire. One machine only (SQLite).
