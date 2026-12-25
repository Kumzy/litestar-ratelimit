"""The limiter to use inside handlers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from litestar_ratelimit._engine import Decision, Hit
from litestar_ratelimit.limits import RateLimit

if TYPE_CHECKING:
    from litestar_ratelimit._engine import Engine

__all__ = ("Decision", "RateLimiter")


class RateLimiter:
    """Applies limits from code, for example to count only failed logins.

    Do not create one: the plugin provides it to handlers and dependencies that ask for this type.

    A limit is a rate string or a ``RateLimit``, whose ``key``, ``cost`` and ``skip`` are ignored. It uses the same
    counter as a route limit with the same scope, name, rate, algorithm and identity. Without a scope, it is
    ``"default"``.
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    async def hit(self, limit: str | RateLimit, key: str, *, cost: int = 1) -> Decision:
        """Consume quota if enough is left.

        Args:
            limit: The limit to apply.
            key: The identity to count for, such as a user ID.
            cost: How much to consume.

        Returns:
            The decision. If the store failed and failures are allowed, or if the plugin is disabled, it allows the hit
            and reports the full quota.

        Raises:
            ValueError: If the limit is not exactly one valid, static rate, or ``cost`` is not an
                integer of at least 0.
            ServiceUnavailableException: If the store failed and ``on_store_error`` is ``"deny"``.
        """
        return await self._apply(_resolve(limit, key, cost), consume=True)

    async def peek(self, limit: str | RateLimit, key: str, *, cost: int = 1) -> Decision:
        """Tell what ``hit`` would decide, without consuming.

        Args:
            limit: The limit to look at.
            key: The identity to count for, such as a user ID.
            cost: How much would be consumed.

        Returns:
            The decision, as for ``hit``.

        Raises:
            ValueError: If the limit is not exactly one valid, static rate, or ``cost`` is not an
                integer of at least 0.
            ServiceUnavailableException: If the store failed and ``on_store_error`` is ``"deny"``.
        """
        return await self._apply(_resolve(limit, key, cost), consume=False)

    async def reset(self, limit: str | RateLimit, key: str) -> None:
        """Give the full quota back.

        Args:
            limit: The limit to reset.
            key: The identity to reset it for.

        Raises:
            ValueError: If the limit is not exactly one valid, static rate.
            ServiceUnavailableException: If the store failed and ``on_store_error`` is ``"deny"``.
        """
        await self._engine.reset(_resolve(limit, key))

    async def _apply(self, hit: Hit, *, consume: bool) -> Decision:
        decisions = await self._engine.apply([hit], consume=consume)
        if decisions is not None:
            return decisions[0]
        return Decision(
            name=hit.limit.name,
            rate=hit.rate,
            allowed=True,
            remaining=hit.capacity,
            replenish_after=None,
            retry_after=None,
        )


def _resolve(limit: str | RateLimit, key: str, cost: int = 1) -> Hit:
    if isinstance(limit, str):
        limit = RateLimit(limit)
    if callable(limit.rate):
        msg = f"the rate of {limit.name!r} depends on a request; use a static rate"
        raise ValueError(msg)  # noqa: TRY004 - documented as a ValueError, like other bad limits
    return Hit(limit, limit.rate, "default" if limit.scope is None else limit.scope, key, cost)
