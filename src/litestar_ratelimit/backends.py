"""Storage backends that enforce rate limits.

A backend pairs a ``limits.aio`` storage with a strategy (here, fixed-window)
and exposes the minimal async surface the middleware needs: :meth:`hit` to
consume quota and :meth:`window_stats` to read remaining quota and reset time.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from limits.aio.storage import MemoryStorage
from limits.aio.strategies import FixedWindowRateLimiter

if TYPE_CHECKING:
    from limits import RateLimitItem, WindowStats


@runtime_checkable
class RateLimitBackend(Protocol):
    """Async backend used to enforce a single rate-limit item against a key."""

    async def hit(self, item: RateLimitItem, key: str, *, cost: int = 1) -> bool:
        """Consume ``cost`` units of ``item`` for ``key``.

        Returns ``True`` if the request is within the limit, ``False`` if it
        would exceed it.
        """
        ...

    async def window_stats(self, item: RateLimitItem, key: str) -> WindowStats:
        """Return the ``(reset_time, remaining)`` stats for ``item``/``key`` without consuming."""
        ...


class InMemoryBackend:
    """In-memory fixed-window backend backed by ``limits.aio`` ``MemoryStorage``.

    Zero-configuration default backend. State is process-local, so it is intended
    for single-process deployments and tests; distributed backends (Redis,
    Memcached) arrive in a later chapter.
    """

    def __init__(self) -> None:
        self._storage = MemoryStorage()
        self._limiter = FixedWindowRateLimiter(self._storage)

    async def hit(self, item: RateLimitItem, key: str, *, cost: int = 1) -> bool:
        """Consume ``cost`` units of ``item`` for ``key``; ``False`` if the limit is exceeded."""
        return await self._limiter.hit(item, key, cost=cost)

    async def window_stats(self, item: RateLimitItem, key: str) -> WindowStats:
        """Return the current ``(reset_time, remaining)`` window stats for ``item``/``key``."""
        return await self._limiter.get_window_stats(item, key)
