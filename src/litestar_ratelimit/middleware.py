"""ASGI middleware that enforces configured rate limits.

The middleware reads the effective limit from the matched route handler's merged
``opt`` (closest layer wins) and falls back to the config default. Enforcement
(consuming quota, emitting headers, and raising 429) is layered on in later tasks.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from litestar.enums import ScopeType
from litestar.middleware import ASGIMiddleware

if TYPE_CHECKING:
    from litestar.types import ASGIApp, Receive, Scope, Send

    from litestar_ratelimit.config import RateLimitConfig


class RateLimitMiddleware(ASGIMiddleware):
    """Enforces the configured rate limits for HTTP requests."""

    scopes = (ScopeType.HTTP,)

    def __init__(self, config: RateLimitConfig) -> None:
        self.config = config

    async def handle(self, scope: Scope, receive: Receive, send: Send, next_app: ASGIApp) -> None:
        """Pass the request through. Limit enforcement is added in a later task."""
        await next_app(scope, receive, send)
