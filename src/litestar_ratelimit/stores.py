"""Where the state of the limits is kept."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from importlib.resources import files
from typing import TYPE_CHECKING, Self

from litestar.exceptions import ImproperlyConfiguredException, MissingDependencyException
from typing_extensions import override

from litestar_ratelimit import _algorithms
from litestar_ratelimit._store import Check, Outcome, Store, StoreError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Sequence
    from types import ModuleType

    from redis.asyncio import Redis

_SWEEP_INTERVAL = 60e6
# Each call to Redis uses a connection. Opening one per request in a burst takes longer than the timeout, and a full
# connection pool raises, so the burst would escape the limits. The default pool holds 100 since redis-py 8.
_MAX_CONCURRENT_CALLS = 50


def _monotonic() -> float:
    """Return whole microseconds, on a clock that is never adjusted."""
    return float(time.monotonic_ns() // 1000)


class MemoryStore(Store):
    """Keeps the state in this process.

    Each worker process counts on its own, so with several workers a client gets the quota several times.
    """

    def __init__(self, *, _clock: Callable[[], float] = _monotonic) -> None:
        self._clock = _clock
        self._entries: dict[str, tuple[float, _algorithms.State]] = {}
        self._next_sweep = 0.0

    @override
    async def apply(self, checks: Sequence[Check], *, consume: bool) -> list[Outcome]:
        # There is no await in here, so nothing else on the event loop runs in between: this is atomic.
        now = self._clock()
        self._sweep(now)

        states = [_algorithms.advance(check, self._state(check.key), now) for check in checks]
        allowed = [
            check.cost <= _algorithms.remaining(check, state, now) for check, state in zip(checks, states, strict=True)
        ]
        if consume and all(allowed):
            for index, check in enumerate(checks):
                if check.cost:
                    states[index] = state = _algorithms.consume(check, states[index], now)
                    self._entries[check.key] = (_algorithms.expiry(check, state), state)
        return [
            _outcome(check, state, now, allowed=fits)
            for check, state, fits in zip(checks, states, allowed, strict=True)
        ]

    @override
    async def reset(self, key: str) -> None:
        self._entries.pop(key, None)

    @override
    async def close(self) -> None:
        self._entries.clear()

    def _state(self, key: str) -> _algorithms.State:
        entry = self._entries.get(key)
        return entry[1] if entry else ()

    def _sweep(self, now: float) -> None:
        """Drop expired entries, at most once a minute."""
        if now >= self._next_sweep:
            self._entries = {key: entry for key, entry in self._entries.items() if entry[0] > now}
            self._next_sweep = now + _SWEEP_INTERVAL


def _outcome(check: Check, state: _algorithms.State, now: float, *, allowed: bool) -> Outcome:
    remaining = _algorithms.remaining(check, state, now)
    can_retry = not allowed and check.cost <= check.capacity
    return Outcome(
        allowed=allowed,
        remaining=remaining,
        replenish_after=_algorithms.wait(check, state, now, remaining + 1) if remaining < check.capacity else None,
        retry_after=_algorithms.wait(check, state, now, check.cost) if can_retry else None,
    )


class RedisStore(Store):
    """Keeps the state in Redis, shared by every process that uses the same database.

    Each call is one atomic script, timed by the clock of the Redis server. Redis Cluster is not supported.
    """

    def __init__(self, client: Redis, *, timeout: float = 1.0, _clock: Callable[[], float] | None = None) -> None:
        """Use an existing client, which stays yours to close.

        The store makes up to 50 calls at once, and the others wait. The connection pool of the client must allow as many
        connections, besides those you use yourself: a call fails if the pool is full. The default pool is enough.

        Args:
            client: The client to use.
            timeout: Seconds a call may take, waiting and connecting included, before it counts as failed.

        Raises:
            MissingDependencyException: If ``redis`` is not installed.
            ImproperlyConfiguredException: If ``client`` is a Redis Cluster client, or ``timeout`` is not positive.
        """
        redis = _import_redis()
        if isinstance(client, redis.asyncio.RedisCluster):
            msg = "RedisStore does not support Redis Cluster"
            raise ImproperlyConfiguredException(msg)
        # every call would fail, and by default be let through
        if not timeout > 0:
            msg = f"timeout must be positive, not {timeout!r}"
            raise ImproperlyConfiguredException(msg)
        self._client = client
        self._timeout = timeout
        self._clock = _clock
        self._owns_client = False
        self._places = asyncio.Semaphore(_MAX_CONCURRENT_CALLS)
        # OSError includes TimeoutError
        self._failures: tuple[type[Exception], ...] = (redis.RedisError, OSError)
        self._script = client.register_script(
            files("litestar_ratelimit").joinpath("_redis.lua").read_text(encoding="utf-8")
        )

    @classmethod
    def from_url(cls, url: str, *, timeout: float = 1.0) -> Self:
        """Connect to ``url``, such as ``redis://localhost:6379/0``. Closing the store closes the connections.

        The store opens up to 50 connections. If the URL sets ``max_connections``, it must not be lower.

        Args:
            url: The URL of the server, with any option that redis-py accepts.
            timeout: Seconds a call may take, waiting and connecting included, before it counts as failed.

        Raises:
            MissingDependencyException: If ``redis`` is not installed.
            ImproperlyConfiguredException: If ``timeout`` is not positive.
        """
        redis = _import_redis()
        store = cls(redis.asyncio.Redis.from_url(url), timeout=timeout)
        store._owns_client = True
        return store

    @override
    async def apply(self, checks: Sequence[Check], *, consume: bool) -> list[Outcome]:
        arguments: list[str | int | float] = [int(consume), self._clock() if self._clock else ""]
        for check in checks:
            arguments += (check.algorithm, check.amount, check.window, check.capacity, check.cost)
        async with self._guard(), self._places:
            replies = await self._script(keys=[check.key for check in checks], args=arguments)
        return [
            Outcome(
                allowed=bool(allowed),
                remaining=remaining,
                replenish_after=None if replenish_after is None else replenish_after / 1000,
                retry_after=None if retry_after is None else retry_after / 1000,
            )
            for allowed, remaining, replenish_after, retry_after in replies
        ]

    @override
    async def reset(self, key: str) -> None:
        async with self._guard(), self._places:
            await self._client.delete(key)

    @override
    async def close(self) -> None:
        # it belongs to an event loop, and an app can be started again on another one
        self._places = asyncio.Semaphore(_MAX_CONCURRENT_CALLS)
        if self._owns_client:
            # does not wait for the calls in progress
            async with self._guard():
                # aclose() would do the same but needs redis 5.0.1
                await self._client.connection_pool.disconnect()

    @asynccontextmanager
    async def _guard(self) -> AsyncIterator[None]:
        """Limit the time spent, and turn the failures of the backend into ``StoreError``."""
        try:
            async with asyncio.timeout(self._timeout):
                yield
        except self._failures as error:
            msg = f"Redis failed: {error!r}"
            raise StoreError(msg) from error


def _import_redis() -> ModuleType:
    try:
        import redis.asyncio  # noqa: PLC0415
    except ImportError as error:
        exception = MissingDependencyException("redis")
        # the default message is about the extras of Litestar. Name redis itself, not the extra of this package: pip
        # would look for this package on PyPI, where it is not published
        exception.detail = "RedisStore needs redis. Install it with `pip install redis`"
        raise exception from error
    return redis
