"""End-to-end integration tests: a real Litestar app driven by AsyncTestClient."""

from __future__ import annotations

from typing import TYPE_CHECKING

import limits.aio.storage.memory as memory_storage
from litestar import Controller, Litestar, get
from litestar.testing import AsyncTestClient

import litestar_ratelimit.middleware as middleware_module
from litestar_ratelimit import RateLimit, RateLimitConfig

if TYPE_CHECKING:
    from typing import Any

    import pytest
    from litestar.connection import ASGIConnection


class _Clock:
    """Frozen, advanceable clock shared by the storage and the middleware."""

    def __init__(self, now: float) -> None:
        self.now = now

    def time(self) -> float:
        return self.now


def _freeze(monkeypatch: pytest.MonkeyPatch, clock: _Clock) -> None:
    monkeypatch.setattr(memory_storage, "time", clock)
    monkeypatch.setattr(middleware_module, "time", clock)


async def _statuses(client: AsyncTestClient[Litestar], path: str, count: int) -> list[int]:
    return [(await client.get(path)).status_code for _ in range(count)]


async def test_dod_eleventh_request_is_429(monkeypatch: pytest.MonkeyPatch) -> None:
    _freeze(monkeypatch, _Clock(1000.0))

    @get("/")
    async def index() -> dict[str, bool]:
        return {"ok": True}

    config = RateLimitConfig(default_limit=RateLimit("10/minute"))
    app = Litestar(route_handlers=[index], middleware=[config.middleware])
    async with AsyncTestClient(app=app) as client:
        statuses = await _statuses(client, "/", 11)
        assert statuses == [200] * 10 + [429]
        blocked = await client.get("/")
        assert blocked.status_code == 429
        assert blocked.headers["Retry-After"] == "60"
        assert blocked.headers["RateLimit"] == '"10/minute";r=0;t=60'


async def test_window_reset_allows_requests_again(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock(1000.0)
    _freeze(monkeypatch, clock)

    @get("/")
    async def index() -> dict[str, bool]:
        return {"ok": True}

    config = RateLimitConfig(default_limit=RateLimit("3/minute"))
    app = Litestar(route_handlers=[index], middleware=[config.middleware])
    async with AsyncTestClient(app=app) as client:
        assert await _statuses(client, "/", 4) == [200, 200, 200, 429]
        clock.now = 1061.0  # advance past the 60s window
        reopened = await client.get("/")
        assert reopened.status_code == 200
        assert reopened.headers["RateLimit"] == '"3/minute";r=2;t=60'


async def test_per_layer_override_end_to_end() -> None:
    @get("/open")
    async def open_route() -> dict[str, bool]:
        return {"ok": True}

    class Reports(Controller):
        path = "/reports"
        opt = {"rate_limit": RateLimit("3/minute")}  # noqa: RUF012

        @get("/list")
        async def list_reports(self) -> dict[str, bool]:
            return {"ok": True}

        @get("/export", opt={"rate_limit": RateLimit("1/minute")})
        async def export(self) -> dict[str, bool]:
            return {"ok": True}

    config = RateLimitConfig(default_limit=RateLimit("5/minute"))
    app = Litestar(route_handlers=[open_route, Reports], middleware=[config.middleware])
    async with AsyncTestClient(app=app) as client:
        assert await _statuses(client, "/reports/export", 2) == [200, 429]  # handler: 1/min
        assert await _statuses(client, "/reports/list", 4) == [200] * 3 + [429]  # controller: 3/min
        assert await _statuses(client, "/open", 6) == [200] * 5 + [429]  # config default: 5/min


async def test_exempt_route_never_blocks_end_to_end() -> None:
    @get("/health", opt={"rate_limit": None})
    async def health() -> dict[str, bool]:
        return {"ok": True}

    config = RateLimitConfig(default_limit=RateLimit("1/minute"))
    app = Litestar(route_handlers=[health], middleware=[config.middleware])
    async with AsyncTestClient(app=app) as client:
        assert await _statuses(client, "/health", 10) == [200] * 10


async def test_custom_key_func_isolates_clients_end_to_end() -> None:
    def by_client_header(connection: ASGIConnection[Any, Any, Any, Any]) -> str:
        return connection.headers.get("x-client", "anon")

    @get("/")
    async def index() -> dict[str, bool]:
        return {"ok": True}

    config = RateLimitConfig(default_limit=RateLimit("2/minute"), key_func=by_client_header)
    app = Litestar(route_handlers=[index], middleware=[config.middleware])
    async with AsyncTestClient(app=app) as client:
        # client "a" exhausts its own quota...
        assert (await client.get("/", headers={"x-client": "a"})).status_code == 200
        assert (await client.get("/", headers={"x-client": "a"})).status_code == 200
        assert (await client.get("/", headers={"x-client": "a"})).status_code == 429
        # ...while client "b" is unaffected
        assert (await client.get("/", headers={"x-client": "b"})).status_code == 200
