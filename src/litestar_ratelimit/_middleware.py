"""Enforcement of the limits declared on the layers."""

from __future__ import annotations

from inspect import isawaitable
from typing import TYPE_CHECKING, TypeVar, cast

from litestar.datastructures import MutableScopeHeaders
from litestar.enums import ScopeType
from litestar.middleware import ASGIMiddleware
from typing_extensions import override

from litestar_ratelimit._engine import Hit
from litestar_ratelimit._headers import rate_limit_headers, retry_after
from litestar_ratelimit.exceptions import RateLimitExceededException
from litestar_ratelimit.limits import Limits

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence
    from typing import Any

    from litestar import Request
    from litestar.handlers import HTTPRouteHandler
    from litestar.types import ASGIApp, Message, Receive, RouteHandlerType, Scope, Send

    from litestar_ratelimit._engine import Decision, Engine
    from litestar_ratelimit.limits import KeyFunc, RateLimit, SkipFunc

T = TypeVar("T")


class RateLimitMiddleware(ASGIMiddleware):
    """Applies the limits of one phase: those with ``before_auth``, or the others."""

    scopes = (ScopeType.HTTP,)

    def __init__(
        self, engine: Engine, *, before_auth: bool, key: KeyFunc, skip: SkipFunc | None, headers: bool
    ) -> None:
        self._engine = engine
        self._before_auth = before_auth
        self._key = key
        self._skip = skip
        self._headers = headers

    @override
    def should_bypass_for_handler(self, handler: RouteHandlerType) -> bool:
        # Litestar asks this once per handler at startup, when the layers are merged
        return super().should_bypass_for_handler(handler) or not self._limits(handler)

    @override
    async def handle(self, scope: Scope, receive: Receive, send: Send, next_app: ASGIApp) -> None:
        if scope["type"] != ScopeType.HTTP or scope["method"] == "OPTIONS":
            await next_app(scope, receive, send)
            return

        # HTTP requests only reach HTTP handlers here, as ``scopes`` leaves the others out
        handler = cast("HTTPRouteHandler", scope["route_handler"])
        request = handler.request_class(scope, receive, send)
        decisions = await self._engine.apply(await self._hits(request), consume=True)
        # none if nothing applies to this request, or if the store failed and that is allowed
        if not decisions:
            await next_app(scope, receive, send)
            return

        refused = [decision for decision in decisions if not decision.allowed]
        if refused:
            headers = rate_limit_headers(decisions) if self._headers else {}
            if (wait := retry_after(refused)) is not None:
                headers["Retry-After"] = wait
            raise RateLimitExceededException(refused, headers=headers)
        await next_app(scope, receive, _add_headers(send, decisions) if self._headers else send)

    def _limits(self, handler: RouteHandlerType) -> list[RateLimit]:
        return [
            limit
            for config in handler.plugin_configs
            if isinstance(config, Limits)
            for limit in config.limits
            if limit.before_auth is self._before_auth
        ]

    async def _hits(self, request: Request[Any, Any, Any]) -> list[Hit]:
        """Resolve the limits that apply to the request."""
        if self._skip and await _call(self._skip, request):
            return []
        # two parts, so that it differs from any scope a user can give
        route = (request.method, request.scope["path_template"])
        hits: list[Hit] = []
        for limit in self._limits(request.route_handler):
            if limit.skip and await _call(limit.skip, request):
                continue
            rate = await _call(limit.rate, request) if callable(limit.rate) else limit.rate
            if rate is None:
                continue
            identity = await _call(limit.key or self._key, request)
            # str() would make one shared identity of a missing one
            if not isinstance(identity, str):
                msg = f"the key of {limit.name!r} must return a str, not {type(identity).__name__}"
                raise TypeError(msg)
            cost = await _call(limit.cost, request) if callable(limit.cost) else limit.cost
            hits.append(Hit(limit, rate, route if limit.scope is None else limit.scope, identity, cost))
        return hits


async def _call(func: Callable[[Request[Any, Any, Any]], T | Awaitable[T]], request: Request[Any, Any, Any]) -> T:
    """Call a sync or async callable of the user."""
    result = func(request)
    return await result if isawaitable(result) else result


def _add_headers(send: Send, decisions: Sequence[Decision]) -> Send:
    """Wrap ``send`` to describe the decisions in the response, unless it is a redirect."""

    async def wrapped(message: Message) -> None:
        if message["type"] == "http.response.start" and not 300 <= message["status"] < 400:  # noqa: PLR2004
            # a copy, because the response cache keeps the original
            message = {**message, "headers": list(message.get("headers", []))}
            headers = MutableScopeHeaders.from_message(message)
            for name, value in rate_limit_headers(decisions).items():
                # the handler or the other phase may have set it
                headers[name] = ", ".join([*headers.getall(name, []), value])
        await send(message)

    return wrapped
