"""Application-level rate-limit configuration.

:class:`RateLimitConfig` is the single object users construct and hand to
Litestar via ``Litestar(middleware=[config.middleware])``. It owns the default
limit, the storage backend, the key function, and header behaviour.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeAlias

from litestar.connection import ASGIConnection

from litestar_ratelimit._keys import remote_address
from litestar_ratelimit.backends import InMemoryBackend
from litestar_ratelimit.middleware import RateLimitMiddleware

if TYPE_CHECKING:
    from litestar_ratelimit.backends import RateLimitBackend
    from litestar_ratelimit.limits import RateLimit

KeyFunc: TypeAlias = Callable[[ASGIConnection[Any, Any, Any, Any]], "str | Awaitable[str]"]
"""A callable mapping a connection to a quota key; may be sync or async."""


@dataclass(slots=True)
class RateLimitConfig:
    """Configuration shared by the rate-limit middleware.

    Args:
        default_limit: Limit applied to any route that does not declare its own
            ``opt["rate_limit"]``. ``None`` means "no limit unless a route opts in".
        backend: Storage backend enforcing the limits. Defaults to a process-local
            in-memory fixed-window backend.
        key_func: Maps a connection to the identity quota is tracked against.
            Defaults to the client's remote IP. May be sync or async.
        set_rate_limit_headers: When ``True`` (default), informational
            ``RateLimit`` / ``RateLimit-Policy`` headers are emitted on responses.
    """

    default_limit: RateLimit | None = None
    backend: RateLimitBackend = field(default_factory=InMemoryBackend)
    key_func: KeyFunc = remote_address
    set_rate_limit_headers: bool = True

    @property
    def middleware(self) -> RateLimitMiddleware:
        """A middleware instance bound to this config, for ``Litestar(middleware=[...])``."""
        return RateLimitMiddleware(self)

    async def key_for(self, connection: ASGIConnection[Any, Any, Any, Any]) -> str:
        """Resolve the quota key for ``connection``, awaiting an async ``key_func`` if needed."""
        result = self.key_func(connection)
        if isinstance(result, Awaitable):
            return await result
        return result
