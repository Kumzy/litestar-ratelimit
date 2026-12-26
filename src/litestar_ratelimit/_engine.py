"""The core shared by the middleware and the injectable limiter."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, get_args

from litestar.exceptions import ImproperlyConfiguredException, ServiceUnavailableException

from litestar_ratelimit._keys import secret_key, storage_key
from litestar_ratelimit._rate import parse_rate
from litestar_ratelimit._store import Check, Store, StoreError
from litestar_ratelimit.limits import Algorithm, OnStoreError, RateLimit

if TYPE_CHECKING:
    from collections.abc import Sequence

_logger = logging.getLogger("litestar_ratelimit")


@dataclass(frozen=True, slots=True)
class Decision:
    """The answer of one limit. Times are in seconds."""

    name: str
    """The name of the limit."""
    rate: str
    """The rate that was applied, such as ``"5/minute"``."""
    allowed: bool
    """Whether this limit lets the hit through."""
    remaining: int
    """How much can be used now."""
    replenish_after: float | None
    """Time until ``remaining`` next rises, or ``None`` at full quota."""
    retry_after: float | None
    """Time until the hit can pass, or ``None`` if it is allowed or can never pass."""


@dataclass(frozen=True, slots=True)
class Hit:
    """One limit with everything that depends on the request resolved."""

    limit: RateLimit
    rate: str
    scope: str | tuple[str, str]
    """A scope given by the user, or the method and path template of a route."""
    identity: str
    cost: int = 1

    @property
    def capacity(self) -> int:
        """The most that can be used at once."""
        return self.limit.burst or parse_rate(self.rate).amount


class Engine:
    """Applies limits to a store, with the plugin-wide defaults."""

    def __init__(  # noqa: PLR0913
        self,
        store: Store,
        *,
        algorithm: Algorithm = "sliding-window",
        on_store_error: OnStoreError = "allow",
        prefix: str = "ratelimit",
        secret: str | bytes | None = None,
        enabled: bool = True,
    ) -> None:
        if algorithm not in get_args(Algorithm):
            msg = f"unknown algorithm: {algorithm!r}"
            raise ImproperlyConfiguredException(msg)
        if on_store_error not in get_args(OnStoreError):
            msg = f"on_store_error must be 'allow' or 'deny', not {on_store_error!r}"
            raise ImproperlyConfiguredException(msg)
        self.store = store
        self.enabled = enabled
        self._algorithm: Algorithm = algorithm
        self._on_store_error: OnStoreError = on_store_error
        self._prefix = prefix
        self._secret = secret_key(secret)

    async def apply(self, hits: Sequence[Hit], *, consume: bool) -> list[Decision] | None:
        """Decide on all hits with one store call, consuming only if ``consume`` is true and all are allowed.

        The limits of the hits must have distinct names.

        Returns:
            One decision per hit, or ``None`` if everything is allowed because the store failed or limiting is disabled.

        Raises:
            ServiceUnavailableException: If the store failed and a limit denies in that case.
            ValueError: If a rate is invalid or a cost is not an integer of at least 0.
        """
        checks = [self._check(hit) for hit in hits]
        if not self.enabled:
            return None
        if not checks:
            return []
        try:
            outcomes = await self.store.apply(checks, consume=consume)
        except StoreError as error:
            self._handle_failure(hits, error)
            return None
        return [
            Decision(
                name=hit.limit.name,
                rate=hit.rate,
                allowed=outcome.allowed,
                remaining=outcome.remaining,
                replenish_after=outcome.replenish_after,
                retry_after=outcome.retry_after,
            )
            for hit, outcome in zip(hits, outcomes, strict=True)
        ]

    async def reset(self, hit: Hit) -> None:
        """Forget what was used. Store failures are handled as in ``apply``."""
        check = self._check(hit)
        if not self.enabled:
            return
        try:
            await self.store.reset(check.key)
        except StoreError as error:
            self._handle_failure([hit], error)

    def _check(self, hit: Hit) -> Check:
        # costs also come from user callables, so the type is not certain
        if isinstance(hit.cost, bool) or not isinstance(hit.cost, int) or hit.cost < 0:
            msg = f"the cost of {hit.limit.name!r} must be an integer of at least 0, not {hit.cost!r}"
            raise ValueError(msg)
        rate = parse_rate(hit.rate)
        algorithm = hit.limit.algorithm or self._algorithm
        # one part or two, so that a scope given by the user never equals that of a route
        scope = (hit.scope,) if isinstance(hit.scope, str) else hit.scope
        # names are compared ignoring case everywhere
        name = hit.limit.name.casefold()
        key = storage_key(
            self._prefix,
            algorithm,
            (*scope, name, str(rate.amount), str(rate.window), str(hit.capacity), hit.identity),
            secret=self._secret,
        )
        # plain integers, because redis-py sends the repr of a subclass such as IntEnum, which is not a number
        return Check(key, algorithm, rate.amount, rate.window, int(hit.capacity), int(hit.cost))

    def _handle_failure(self, hits: Sequence[Hit], error: StoreError) -> None:
        """Log the failure, and raise if any limit denies."""
        if any((hit.limit.on_store_error or self._on_store_error) == "deny" for hit in hits):
            _logger.error("The rate limit store failed, so the request was refused: %s", error)
            raise ServiceUnavailableException from error
        _logger.error("The rate limit store failed, so the limits were not applied: %s", error)
