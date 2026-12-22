"""Records each model and ERP call made for a case: how long it took, its tokens and how it ended.

`tracing` names the case; `span` marks one call and does nothing when no case is being traced. Only the
kind of an error is kept, because its text can quote the invoice.
"""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

log = logging.getLogger("desk.trace")
_open: ContextVar[list | None] = ContextVar("open_trace", default=None)


@dataclass
class Span:
    kind: str  # model or erp
    name: str
    started: float = 0
    seconds: float = 0
    attempts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    problem: str = ""


@contextmanager
def span(kind: str, name: str) -> Iterator[Span]:
    one, start = Span(kind, name, time.time()), time.monotonic()
    try:
        yield one
    except BaseException as error:
        one.problem = type(error).__name__
        raise
    finally:
        one.seconds = one.seconds or round(time.monotonic() - start, 3)  # a recorded call brings its own
        kept = _open.get()
        if kept is not None:
            kept.append(one)


@contextmanager
def tracing(store, case_id: int, step: str) -> Iterator[None]:
    """Saves the calls made inside, also when the step fails. A killed process loses its last step."""
    kept: list[Span] = []
    token = _open.set(kept)
    try:
        yield
    finally:
        _open.reset(token)
        try:
            store.save_spans(case_id, step, kept)
        except Exception:  # losing a trace must not stop an invoice
            log.exception("the trace of case %s was not saved", case_id)
