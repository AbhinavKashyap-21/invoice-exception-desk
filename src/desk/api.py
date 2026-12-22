"""The HTTP API of the desk. Run it with `uvicorn --factory desk.api:from_env`."""

import json
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from desk.erp.client import ErpError
from desk.extract.reader import MAX_BYTES
from desk.workflow.access import ROLES, find_user
from desk.workflow.metrics import numbers, prices_from_env
from desk.workflow.service import CannotApprove, Desk, NotAllowed, User
from desk.workflow.store import MOVES, Conflict

WEB = Path(__file__).with_name("web")
SCREEN_RULES = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self';"
    " font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
Reason = Annotated[str, Field(min_length=3, max_length=500)]


class Action(BaseModel):
    version: int  # the version the person was looking at
    reason: Reason


class Correction(Action):
    changes: dict


class Retry(BaseModel):
    version: int


def create_app(desk: Desk) -> FastAPI:
    app, store = FastAPI(title="Invoice Exception Desk", redoc_url=None), desk.store
    prices = prices_from_env()

    def may(permission: str):
        def check(authorization: str = Header("")) -> User:
            scheme, _, token = authorization.partition(" ")
            user = find_user(store, token) if scheme.lower() == "bearer" and token else None
            if user is None:
                raise HTTPException(401, "send a valid token", {"WWW-Authenticate": "Bearer"})
            if permission not in ROLES[user.role]:
                raise HTTPException(403, f"a {user.role} may not do this")
            return user

        return Depends(check)

    for error, status in ((Conflict, 409), (CannotApprove, 422), (ValueError, 422), (NotAllowed, 403)):
        app.add_exception_handler(
            error, lambda request, e, status=status: JSONResponse({"detail": str(e)}, status)
        )
    app.add_exception_handler(KeyError, lambda request, e: JSONResponse({"detail": "no such case"}, 404))
    app.add_exception_handler(
        ErpError, lambda request, e: JSONResponse({"detail": "The ERP cannot be reached. Try again."}, 503)
    )

    def get(case_id: int) -> dict:
        case = store.case(case_id)
        if case is None:
            raise KeyError(case_id)
        return case

    def show(case: dict) -> dict:
        return shown([case])[0]

    def shown(cases: list[dict]) -> list[dict]:
        decisions = store.latest_decisions([c["id"] for c in cases])
        return [_public(c, decisions.get(c["id"])) for c in cases]

    def _public(case: dict, decision: dict | None) -> dict:
        kept = ("id", "state", "version", "received_at", "updated_at", "route", "problem", "erp_id")
        return {k: case[k] for k in kept} | {
            "invoice": json.loads(case["invoice"] or "null"),
            "doubts": json.loads(case["doubts"]),
            "decision": decision,
        }

    @app.get("/health")
    def health() -> dict:
        store.rows("SELECT 1")
        return {"ok": True}

    @app.post("/cases", status_code=201)
    async def send(request: Request, user: Annotated[User, may("send")]):
        """The body is the PDF itself. Sending the same file again returns the first case."""
        content = bytearray()
        async for chunk in request.stream():
            content += chunk
            if len(content) > MAX_BYTES:
                raise HTTPException(413, "the file is too large")
        if not content.startswith(b"%PDF-"):
            raise HTTPException(415, "send a PDF")
        case_id, new = await run_in_threadpool(desk.ingest, bytes(content), user.name)
        return JSONResponse({"id": case_id, "new": new}, 201 if new else 200)

    @app.get("/cases")
    def queue(
        user: Annotated[User, may("view")],
        state: str = "in_review",
        after: int = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> list[dict]:
        """Oldest first. For the next page, send the last id as `after`."""
        if state not in MOVES:
            raise ValueError(f"no such state: {state}")
        sql = "SELECT * FROM cases WHERE state = ? AND id > ? ORDER BY id LIMIT ?"
        return shown(store.rows(sql, state, after, limit))

    @app.get("/cases/{case_id}")
    def case(case_id: int, user: Annotated[User, may("view")]) -> dict:
        return show(get(case_id))

    @app.get("/me")
    def me(user: Annotated[User, may("view")]) -> dict:
        return {"name": user.name, "role": user.role, "may": sorted(ROLES[user.role])}

    @app.get("/summary")
    def summary(user: Annotated[User, may("view")]) -> dict[str, int]:
        """How many cases are in each state."""
        found = store.rows("SELECT state, COUNT(*) AS n FROM cases GROUP BY state")
        return dict.fromkeys(MOVES, 0) | {r["state"]: r["n"] for r in found}

    @app.get("/cases/{case_id}/review")
    def review(case_id: int, user: Annotated[User, may("view")]) -> dict:
        found = get(case_id)
        return show(found) | desk.review(found, user)

    @app.get("/cases/{case_id}/pages/{number}")
    def page(case_id: int, number: int, user: Annotated[User, may("view")]):
        path = desk.page_folder(get(case_id)) / f"{number}.jpg"
        if not path.is_file():
            raise HTTPException(404, "no such page")
        return FileResponse(path, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/cases/{case_id}/document")
    def document(case_id: int, user: Annotated[User, may("view")]):
        headers = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"}
        return FileResponse(desk.file(get(case_id)), media_type="application/pdf", headers=headers)

    @app.post("/cases/{case_id}/correct")
    def correct(case_id: int, body: Correction, user: Annotated[User, may("correct")]) -> dict:
        desk.correct(case_id, body.version, body.changes, body.reason, user)
        return show(get(case_id))

    @app.post("/cases/{case_id}/approve")
    def approve(case_id: int, body: Action, user: Annotated[User, may("approve")]) -> dict:
        desk.approve(case_id, body.version, body.reason, user)
        return show(get(case_id))

    @app.post("/cases/{case_id}/reject")
    def reject(case_id: int, body: Action, user: Annotated[User, may("reject")]) -> dict:
        desk.reject(case_id, body.version, body.reason, user)
        return show(get(case_id))

    @app.post("/cases/{case_id}/retry")
    def retry(case_id: int, body: Retry, user: Annotated[User, may("retry")]) -> dict:
        desk.retry_posting(case_id, body.version, user)
        return show(get(case_id))

    @app.get("/cases/{case_id}/audit")
    def audit(case_id: int, user: Annotated[User, may("audit")]) -> list[dict]:
        rows = store.rows("SELECT * FROM audit_events WHERE case_id = ? ORDER BY id", case_id)
        return [r | {"detail": json.loads(r["detail"])} for r in rows]

    @app.get("/cases/{case_id}/trace")
    def trace(case_id: int, user: Annotated[User, may("view")]) -> list[dict]:
        """Each model and ERP call made for the case, oldest first."""
        return store.rows("SELECT * FROM spans WHERE case_id = ? ORDER BY started, id", get(case_id)["id"])

    @app.get("/numbers")
    def watch(user: Annotated[User, may("view")], days: Annotated[float, Query(gt=0, le=366)] = 30) -> dict:
        return numbers(store, days, prices)

    @app.get("/audit/check")
    def audit_check(user: Annotated[User, may("audit")]) -> dict:
        """Keep a copy of `newest` outside this system: it shows whether events were cut off the end."""
        broken = store.check_audit()
        newest = store.rows("SELECT id, hash FROM audit_events ORDER BY id DESC LIMIT 1")
        return {"intact": broken is None, "first_broken": broken, "newest": newest[0] if newest else None}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        """The screen runs only its own script and cannot be framed. Answers are not kept on disk."""
        response = await call_next(request)
        if request.url.path != "/docs":  # the API explorer loads its script from elsewhere
            response.headers.setdefault("Content-Security-Policy", SCREEN_RULES)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(WEB / "index.html")

    app.mount("/web", StaticFiles(directory=WEB), name="web")
    return app


def from_env() -> FastAPI:
    from desk.settings import make_desk

    return create_app(make_desk())
