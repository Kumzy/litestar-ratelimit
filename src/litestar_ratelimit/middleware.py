"""ASGI middleware that enforces configured rate limits.

For each matched HTTP request the middleware resolves the effective limit from
the route handler's merged ``opt`` (closest layer wins), falling back to the
config default. It consumes quota from the backend and raises ``429`` (with
``Retry-After`` and ``RateLimit`` headers) when the limit is exceeded; on success
it injects the informational ``RateLimit`` headers. Unmatched and exempt routes
pass through.
"""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

from litestar.connection import ASGIConnection
from litestar.datastructures import MutableScopeHeaders
from litestar.enums import ScopeType
from litestar.middleware import ASGIMiddleware
from typing_extensions import override

from litestar_ratelimit.exceptions import RateLimitExceededError
from litestar_ratelimit.headers import build_rate_limit_headers
from litestar_ratelimit.limits import RateLimit

if TYPE_CHECKING:
    from typing import Any

    from litestar.types import ASGIApp, Message, Receive, Scope, Send

    from litestar_ratelimit.config import RateLimitConfig


class RateLimitMiddleware(ASGIMiddleware):
    """Enforces the configured rate limits for HTTP requests."""

    scopes = (ScopeType.HTTP,)

    def __init__(self, config: RateLimitConfig) -> None:
        self.config = config

    @override
    async def handle(self, scope: Scope, receive: Receive, send: Send, next_app: ASGIApp) -> None:
        """Resolve the effective limit, consume quota, and raise/annotate accordingly."""
        limit = self._resolve_limit(scope)
        if limit is None:
            await next_app(scope, receive, send)
            return

        connection: ASGIConnection[Any, Any, Any, Any] = ASGIConnection(scope, receive=receive, send=send)
        key = f"ratelimit::{limit.name}::{await self.config.key_for(connection)}"

        allowed = await self.config.backend.hit(limit.item, key)
        stats = await self.config.backend.window_stats(limit.item, key)
        reset_seconds = max(0, math.ceil(stats.reset_time - time.time()))

        if not allowed:
            raise RateLimitExceededError(headers=self._rejection_headers(limit, stats.remaining, reset_seconds))

        if self.config.set_rate_limit_headers:
            success_headers = build_rate_limit_headers(
                limit=limit, remaining=stats.remaining, reset_seconds=reset_seconds, rejected=False
            )
            send = self._wrap_send(send, success_headers)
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

    def _rejection_headers(self, limit: RateLimit, remaining: int, reset_seconds: int) -> dict[str, str]:
        """Headers for a 429 response: full ``RateLimit`` set if enabled, else just ``Retry-After``."""
        if self.config.set_rate_limit_headers:
            return build_rate_limit_headers(
                limit=limit, remaining=remaining, reset_seconds=reset_seconds, rejected=True
            )
        return {"Retry-After": str(reset_seconds)}

    @staticmethod
    def _wrap_send(send: Send, headers: dict[str, str]) -> Send:
        """Wrap ``send`` to inject ``headers`` onto the ``http.response.start`` message."""

        async def wrapped_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                scope_headers = MutableScopeHeaders(message)
                for name, value in headers.items():
                    scope_headers[name] = value
            await send(message)

        return wrapped_send
