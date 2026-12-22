"""The numbers to watch, and the alerts raised from them: `python -m desk check`."""

import json
import os
from collections import Counter

from desk.workflow.store import Store

HOUR, DAY = 3600, 86400
OPEN = ("received", "extracted", "in_review", "failed", "approved", "post_failed")
OLDEST_HOURS = 4
POSTING_FAILURES = 0.02
DRIFT = 0.15
ENOUGH = 50  # decisions on each side before a drift is believed: fewer can swing that far by chance


# Databricks units (DBU) per million tokens in and out, pay per token, from the provider's list on 2026-12-22:
# https://www.databricks.com/product/pricing/foundation-model-serving. A DBU's price is in the contract.
PRICES = {
    "databricks-qwen3-next-80b-a3b-instruct": [2.143, 17.143],
    "databricks-llama-4-maverick": [7.143, 21.429],
    "databricks-gemma-3-12b": [2.143, 7.143],
}


def prices_from_env() -> dict[str, list[float]]:
    """MODEL_PRICES replaces the list above: {"model": [per million in, per million out]}, in any currency."""
    given = os.environ.get("MODEL_PRICES")
    return json.loads(given) if given else PRICES


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def percentile(values: list[float], q: float) -> float | None:
    return round(sorted(values)[min(len(values) - 1, int(q * len(values)))], 2) if values else None


def _approved_by_rules(store: Store, start: float, end: float) -> tuple[int, int]:
    """Of the cases first decided in this time: how many the rules approved, and how many there were."""
    rows = store.rows(
        "SELECT outcome, COUNT(*) AS n FROM decisions WHERE id IN"
        " (SELECT MIN(id) FROM decisions GROUP BY case_id) AND at > ? AND at <= ? GROUP BY outcome",
        start,
        end,
    )
    found = {r["outcome"]: r["n"] for r in rows}
    return found.get("approve", 0), sum(found.values())


def _held(store: Store, since: float) -> dict[str, int]:
    """During a rollout: invoices held only because automatic approval is off, how many of those a person has
    settled, and how many of the settled were corrected or rejected. The last would have been mistakes."""
    [found] = store.rows(
        "WITH first AS (SELECT MIN(id) AS id, case_id FROM decisions GROUP BY case_id HAVING MIN(at) > ?),"
        " held AS (SELECT case_id FROM first JOIN findings ON decision_id = first.id"
        "  GROUP BY case_id HAVING GROUP_CONCAT(DISTINCT code) = 'APPROVAL_OFF')"
        " SELECT COUNT(*) AS held, COALESCE(SUM(state NOT IN ('in_review')), 0) AS settled,"
        " COALESCE(SUM(state != 'in_review' AND (state = 'rejected'"
        "  OR EXISTS (SELECT 1 FROM corrections c WHERE c.case_id = cases.id))), 0) AS would_be_wrong"
        " FROM cases WHERE id IN (SELECT case_id FROM held)",
        since,
    )
    return found


def _postings(store: Store, start: float) -> Counter:
    rows = store.rows(
        "SELECT action, COUNT(*) AS n FROM audit_events WHERE at > ?"
        " AND action IN ('posted', 'posting_refused', 'posting_failed') GROUP BY action",
        start,
    )
    return Counter({r["action"]: r["n"] for r in rows})


def _oldest(store: Store) -> dict | None:
    marks = ", ".join("?" * len(OPEN))
    sql = f"SELECT id, state, received_at FROM cases WHERE state IN ({marks}) ORDER BY received_at LIMIT 1"
    found = store.rows(sql, *OPEN)
    if not found:
        return None
    hours = (store.clock() - found[0]["received_at"]) / HOUR
    return {"case": found[0]["id"], "state": found[0]["state"], "hours": round(hours, 2)}


def numbers(store: Store, days: float = 30, prices: dict[str, list[float]] | None = None) -> dict:
    prices = prices or {}
    now = store.clock()
    since = now - days * DAY
    approved, decided = _approved_by_rules(store, since, now)
    codes = store.rows(
        "SELECT code, COUNT(DISTINCT decision_id) AS n FROM findings WHERE decision_id IN"
        " (SELECT MIN(id) FROM decisions GROUP BY case_id HAVING MIN(at) > ?)"
        " GROUP BY code ORDER BY n DESC, code",
        since,
    )
    events = store.rows(
        "SELECT action, detail FROM audit_events WHERE at > ? AND actor != 'rules'"
        " AND action IN ('approved', 'rejected')",
        since,
    )
    overrode = Counter(c for e in events for c in json.loads(e["detail"]).get("overrode", []))
    fields = store.rows(
        "SELECT field, COUNT(*) AS n FROM corrections WHERE at > ? GROUP BY field ORDER BY n DESC, field",
        since,
    )
    posted = _postings(store, since)
    spans = store.rows("SELECT * FROM spans WHERE started > ?", since)
    calls = {}
    for name in sorted({(s["kind"], s["name"]) for s in spans}):
        mine = [s for s in spans if (s["kind"], s["name"]) == name]
        calls[" ".join(name)] = {
            "calls": len(mine),
            "failed": sum(bool(s["problem"]) for s in mine),
            "attempts": sum(s["attempts"] for s in mine),
            "seconds_p50": percentile([s["seconds"] for s in mine], 0.5),
            "seconds_p95": percentile([s["seconds"] for s in mine], 0.95),
        }
    model_spans = [s for s in spans if s["kind"] == "model"]
    unpriced = sorted({s["name"] for s in model_spans} - prices.keys())
    read = len({s["case_id"] for s in model_spans})
    tokens = [sum(s[k] for s in model_spans) for k in ("input_tokens", "output_tokens")]
    cost = None
    if read and not unpriced:
        cost = sum(
            (s["input_tokens"] * prices[s["name"]][0] + s["output_tokens"] * prices[s["name"]][1]) / 1e6
            for s in model_spans
        )
    return {
        "days": days,
        "decided": decided,
        "approved_by_rules": _share(approved, decided),
        "codes": {r["code"]: r["n"] for r in codes},
        "held_though_clean": _held(store, since),
        "people": dict(Counter(e["action"] for e in events)),
        "overridden_codes": dict(overrode.most_common()),
        "corrected_fields": {r["field"]: r["n"] for r in fields},
        "postings": dict(posted),
        "posting_failures": _share(posted.total() - posted["posted"], posted.total()),
        "oldest_open": _oldest(store),
        "invoices_read": read,
        "input_tokens": tokens[0],
        "output_tokens": tokens[1],
        "model_cost": cost and round(cost, 4),
        "model_cost_per_invoice": cost and round(cost / read, 6),
        "models_without_a_price": unpriced,
        "calls": calls,
    }


def alerts(store: Store) -> list[str]:
    """What someone should look at now, in words."""
    now, out = store.clock(), []
    oldest = _oldest(store)
    if oldest and oldest["hours"] > OLDEST_HOURS:
        out.append(f"case {oldest['case']} has been open for {oldest['hours']:.1f} hours ({oldest['state']})")
    posted = _postings(store, now - DAY)
    failed = posted.total() - posted["posted"]
    if posted and failed / posted.total() > POSTING_FAILURES:
        out.append(f"{failed} of {posted.total()} postings failed in the last day")
    today, count = _approved_by_rules(store, now - DAY, now)
    before, count_before = _approved_by_rules(store, now - 8 * DAY, now - DAY)
    if min(count, count_before) >= ENOUGH:
        new, old = today / count, before / count_before
        if abs(new - old) >= DRIFT:
            out.append(f"the rules approved {new:.0%} in the last day, against {old:.0%} in the week before")
    broken = store.check_audit()
    if broken is not None:
        out.append(f"audit event {broken} was changed")
    return out
