"""A stand-in for a customer's ERP, faults included.

It deliberately does not stop duplicates by itself: only the idempotency key does. That way a client that
retries carelessly shows up in the tests. Run it with `uvicorn --factory desk.erp.server:from_env`.
"""

import json
import os
import random
import threading
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from desk.domain import norm_id, norm_name


@dataclass
class Faults:
    """Chance of each fault per request. `lost_reply` does the work, then fails: the dangerous one."""

    rate_limit: float = 0
    unavailable: float = 0
    lost_reply: float = 0
    seed: int = 0


def create_app(data: dict, faults: Faults | None = None) -> FastAPI:
    app = FastAPI(title="Mock ERP")
    faults = faults or Faults()
    rng, lock = random.Random(faults.seed), threading.Lock()
    orders = {norm_id(o["number"]): o for o in data["orders"]}
    posted: list[dict] = data["posted"]
    replies: dict[str, tuple[dict, dict]] = {}  # idempotency key -> request, first reply
    app.state.posted, app.state.data = posted, data

    @app.middleware("http")
    async def misbehave(request: Request, call_next):
        with lock:
            limited, down, lost = (
                rng.random() < p for p in (faults.rate_limit, faults.unavailable, faults.lost_reply)
            )
        if limited:
            return JSONResponse({"detail": "slow down"}, 429, headers={"Retry-After": "1"})
        if down:
            return JSONResponse({"detail": "unavailable"}, 503)
        response = await call_next(request)
        return JSONResponse({"detail": "gateway timeout"}, 504) if lost else response

    @app.get("/vendors")
    def vendors(tax_id: str | None = None, name: str | None = None) -> list[dict]:
        if tax_id:
            return [v for v in data["vendors"] if norm_id(v["tax_id"]) == norm_id(tax_id)]
        if name:
            return [v for v in data["vendors"] if norm_name(v["name"]) == norm_name(name)]
        raise HTTPException(400, "give a tax_id or a name")

    @app.get("/purchase-orders/{number}")
    def purchase_order(number: str) -> dict:
        if norm_id(number) not in orders:
            raise HTTPException(404, "no such purchase order")
        return orders[norm_id(number)]

    @app.get("/invoices")
    def invoices(vendor_id: str) -> list[dict]:
        return [p for p in posted if p["vendor_id"] == vendor_id]

    @app.post("/invoices", status_code=201)
    def post_invoice(body: dict, idempotency_key: str | None = Header(None)) -> dict:
        needed = {"vendor_id", "invoice_number", "invoice_date", "total", "po_number", "lines"}
        if needed - body.keys():
            raise HTTPException(422, f"missing: {sorted(needed - body.keys())}")
        with lock:
            if idempotency_key in replies:
                first, reply = replies[idempotency_key]
                if first != body:
                    raise HTTPException(422, "this key was used for a different invoice")
                return reply
            order = orders.get(norm_id(body["po_number"]))
            for item in body["lines"]:
                for line in order["lines"] if order else []:
                    if line["line_no"] == item["line_no"]:
                        line["billed"] = str(Decimal(line["billed"]) + Decimal(item["quantity"]))
            reply = {"id": f"DOC-{len(posted) + 1:06d}"}
            kept = ("vendor_id", "invoice_number", "invoice_date", "total")
            posted.append(reply | {k: body[k] for k in kept})
            if idempotency_key:
                replies[idempotency_key] = (body, reply)
            return reply

    return app


def from_env() -> FastAPI:
    data = json.loads(Path(os.environ.get("ERP_DATA", "data/dev/erp.json")).read_text(encoding="utf-8"))
    rate = float(os.environ.get("ERP_FAULT_RATE", "0"))
    return create_app(data, Faults(rate, rate, rate))
