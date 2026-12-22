"""Calls an ASGI app in the same process, without a network. One event loop serves every client."""

import asyncio
import threading
from functools import cache

import httpx

_lock = threading.Lock()


@cache
def _start() -> asyncio.AbstractEventLoop:
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    return loop


def _loop() -> asyncio.AbstractEventLoop:
    with _lock:  # two first calls at once must not start two loops
        return _start()


class _Transport(httpx.BaseTransport):
    def __init__(self, app):
        self.inner = httpx.ASGITransport(app=app)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        async def ask() -> httpx.Response:
            answer = await self.inner.handle_async_request(request)
            return httpx.Response(answer.status_code, headers=answer.headers, content=await answer.aread())

        request.read()
        return asyncio.run_coroutine_threadsafe(ask(), _loop()).result(30)


def client(app) -> httpx.Client:
    return httpx.Client(transport=_Transport(app), base_url="http://in-process")
