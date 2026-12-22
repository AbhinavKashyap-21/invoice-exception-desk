"""Builds the desk from the environment: DESK_HOME for its files, ERP_URL and ERP_TOKEN for the ERP, and
DESK_AUTO_UP_TO for the largest total approved without a person (0 for none, unset for no extra limit)."""

import os
from decimal import Decimal
from pathlib import Path

import httpx

from desk.erp.client import ErpClient
from desk.policy import Policy
from desk.workflow.service import Desk
from desk.workflow.store import Store


def make_store() -> Store:
    return Store(Path(os.environ.get("DESK_HOME", "data/desk")) / "desk.db")


def make_policy() -> Policy:
    limit = os.environ.get("DESK_AUTO_UP_TO")
    return Policy(auto_up_to=Decimal(limit)) if limit else Policy()  # not a number: does not start


def make_desk() -> Desk:
    token = os.environ.get("ERP_TOKEN")
    http = httpx.Client(
        base_url=os.environ.get("ERP_URL", "http://127.0.0.1:8100"),
        timeout=15,
        headers={"Authorization": f"Bearer {token}"} if token else {},
    )
    store = make_store()
    # Few quick retries here: the queue and the outbox do the long waiting.
    return Desk(store, store.path.parent / "files", ErpClient(http, attempts=3), make_policy())
