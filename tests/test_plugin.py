"""The plugin's setup: startup checks, injection and shutdown."""

import logging
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from litestar import Litestar, get
from litestar.di import NamedDependency, Provider, TypeDependency
from litestar.exceptions import ImproperlyConfiguredException
from litestar.testing import AsyncTestClient
from typing_extensions import override

from litestar_ratelimit import Limits, MemoryStore, RateLimiter, RateLimitPlugin
from litestar_ratelimit._store import StoreError


class ClosingStore(MemoryStore):
    def __init__(self, error: Exception | None = None) -> None:
        super().__init__()
        self.closed = 0
        self.error = error

    @override
    async def close(self) -> None:
        self.closed += 1
        if self.error:
            raise self.error


@get("/", plugin_configs=[Limits("1/minute")], sync_to_thread=False)
def index() -> str:
    return "ok"


@get("/hit")
async def hit(limiter: TypeDependency[RateLimiter]) -> bool:
    return (await limiter.hit("1/minute", "ann")).allowed


async def test_the_defaults_limit_by_address() -> None:
    async with AsyncTestClient(Litestar([index], plugins=[RateLimitPlugin()])) as client:
        assert [(await client.get("/")).status_code for _ in range(2)] == [200, 429]


async def test_disabled_limits_nothing_but_still_injects() -> None:
    app = Litestar([index, hit], plugins=[RateLimitPlugin(enabled=False)], openapi_config=None)
    assert not app.middleware
    async with AsyncTestClient(app) as client:
        for _ in range(3):
            response = await client.get("/")
            assert response.status_code == 200
            assert "ratelimit" not in response.headers
            assert (await client.get("/hit")).json() is True


@pytest.mark.parametrize("scopes", [None, ["request", "handler"]])
async def test_the_limiter_is_injected_by_type(scopes: list[str] | None) -> None:
    async def allowed(limiter: TypeDependency[RateLimiter]) -> bool:
        return (await limiter.hit("1/minute", "bob")).allowed

    @get("/dependency", dependencies={"allowed": Provider(allowed, key="allowed", scope="request")})
    async def through_dependency(allowed: NamedDependency[bool]) -> bool:
        return allowed

    app = Litestar([hit, through_dependency], plugins=[RateLimitPlugin()], dependency_scopes=scopes)
    async with AsyncTestClient(app) as client:
        for path in ("/hit", "/dependency"):
            assert [(await client.get(path)).json() for _ in range(2)] == [True, False]


def test_limits_without_the_plugin_fail_at_startup() -> None:
    with pytest.raises(ImproperlyConfiguredException, match="RateLimitPlugin"):
        Litestar([index])


def test_a_second_plugin_fails_at_startup() -> None:
    with pytest.raises(ImproperlyConfiguredException, match="one RateLimitPlugin"):
        Litestar([index], plugins=[RateLimitPlugin(), RateLimitPlugin()])


@pytest.mark.parametrize(
    ("option", "value"), [("algorithm", "token-bucket"), ("on_store_error", "Deny"), ("secret", "short")]
)
def test_bad_options_fail_at_startup(option: str, value: str) -> None:
    options: dict[str, Any] = {option: value}
    with pytest.raises(ImproperlyConfiguredException, match=option):
        RateLimitPlugin(**options)


def test_importing_limits_alone_is_enough() -> None:
    code = "from litestar_ratelimit.limits import Limits; print(Limits.plugin_class.__name__)"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)  # noqa: S603
    assert result.stdout.strip() == "RateLimitPlugin"


@pytest.mark.parametrize("enabled", [True, False])
async def test_shutdown_closes_the_store(*, enabled: bool) -> None:
    store = ClosingStore()
    async with AsyncTestClient(Litestar([index], plugins=[RateLimitPlugin(store=store, enabled=enabled)])):
        assert store.closed == 0
    assert store.closed == 1


async def test_the_store_is_closed_after_the_lifespans_of_the_app() -> None:
    store = ClosingStore()
    closed: list[int] = []

    @asynccontextmanager
    async def lifespan(_: Litestar) -> AsyncIterator[None]:
        yield
        closed.append(store.closed)

    async with AsyncTestClient(Litestar([], plugins=[RateLimitPlugin(store=store)], lifespan=[lifespan])):
        pass
    assert (closed, store.closed) == ([0], 1)


async def test_a_failed_startup_closes_the_store() -> None:
    def fail() -> None:
        msg = "no database"
        raise RuntimeError(msg)

    store = ClosingStore()
    app = Litestar([], plugins=[RateLimitPlugin(store=store)], on_startup=[fail])
    # Litestar wraps the error in a group
    with pytest.raises(ExceptionGroup):
        async with app.lifespan():
            pytest.fail("started")
    assert store.closed == 1


async def test_a_store_that_fails_to_close_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    app = Litestar([], plugins=[RateLimitPlugin(store=ClosingStore(StoreError("gone")))])
    async with AsyncTestClient(app):
        pass
    assert [(r.name, r.levelno) for r in caplog.records] == [("litestar_ratelimit", logging.ERROR)]
    assert "gone" in caplog.text
