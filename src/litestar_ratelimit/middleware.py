"""ASGI middleware that enforces configured rate limits.

For each matched HTTP request the middleware resolves the effective limit from
the route handler's merged ``opt`` (closest layer wins), falling back to the
config default. It consumes quota from the backend and raises ``429`` when the
limit is exceeded. Unmatched routes and explicitly-exempt routes pass through.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from litestar.connection import ASGIConnection
from litestar.enums import ScopeType
from litestar.exceptions import TooManyRequestsException
from litestar.middleware import ASGIMiddleware

from litestar_ratelimit.limits import RateLimit

if TYPE_CHECKING:
    from typing import Any

    from litestar.types import ASGIApp, Receive, Scope, Send

    from litestar_ratelimit.config import RateLimitConfig


class RateLimitMiddleware(ASGIMiddleware):
    """Enforces the configured rate limits for HTTP requests."""

    scopes = (ScopeType.HTTP,)

    def __init__(self, config: RateLimitConfig) -> None:
        self.config = config

    async def handle(self, scope: Scope, receive: Receive, send: Send, next_app: ASGIApp) -> None:
        """Resolve the effective limit, consume quota, and raise ``429`` if exceeded."""
        limit = self._resolve_limit(scope)
        if limit is None:
            await next_app(scope, receive, send)
            return

        connection: ASGIConnection[Any, Any, Any, Any] = ASGIConnection(scope, receive=receive, send=send)
        user_key = await self.config.key_for(connection)
        key = f"ratelimit::{limit.name}::{user_key}"

        if not await self.config.backend.hit(limit.item, key):
            raise TooManyRequestsException

        await next_app(scope, receive, send)

    def _resolve_limit(self, scope: Scope) -> RateLimit | None:
        """Return the limit in effect for ``scope``, or ``None`` to bypass.

        Reads ``route_handler.opt["rate_limit"]`` (already merged by Litestar with
        closest-layer-wins precedence). An explicit ``None`` exempts the route; a
        missing key falls back to ``config.default_limit``. ``str`` values are
        coerced to :class:`RateLimit`.
        """
        # ``handle`` runs only after routing, so a matched route handler is always
        # present; unmatched paths (404) never reach this middleware.
        opt = scope["route_handler"].opt
        if "rate_limit" not in opt:
            return self.config.default_limit
        value = opt["rate_limit"]
        if value is None or isinstance(value, RateLimit):
            return value
        if isinstance(value, str):
            return RateLimit(value)
        msg = f"opt['rate_limit'] must be a RateLimit, str, or None, not {type(value).__name__}"
        raise TypeError(msg)
