"""Declaration of rate limits, on the app or any layer below it."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import KW_ONLY, dataclass
from typing import Any, Literal, NoReturn, Self, TypeAlias, get_args

from litestar import Request
from litestar.exceptions import ImproperlyConfiguredException
from litestar.plugins.base import PluginConfig
from typing_extensions import override

from litestar_ratelimit._rate import MAX_AMOUNT, parse_rate, split_rates

Algorithm: TypeAlias = Literal["fixed-window", "moving-window", "sliding-window", "gcra"]
OnStoreError: TypeAlias = Literal["allow", "deny"]

KeyFunc: TypeAlias = Callable[[Request[Any, Any, Any]], str | Awaitable[str]]
RateFunc: TypeAlias = Callable[[Request[Any, Any, Any]], str | None | Awaitable[str | None]]
CostFunc: TypeAlias = Callable[[Request[Any, Any, Any]], int | Awaitable[int]]
SkipFunc: TypeAlias = Callable[[Request[Any, Any, Any]], bool | Awaitable[bool]]


@dataclass(frozen=True)
class RateLimit:
    """One limit and how it applies to a request.

    Callables receive the ``Request`` and may be sync or async. Sync ones run on the event loop, so they must not block.

    Args:
        rate: A rate such as ``"10/minute"`` or ``"5 per 2 hours"``, or a callable returning one, or returning
            ``None`` for no limit on this request.
        name: Name used in headers, in storage keys and to merge layers. Must be printable ASCII. Defaults to the
            rate string, or to the callable's ``__name__``. Required for lambdas.
        key: Returns the client identity. Defaults to the plugin's ``key``.
        scope: Routes using the same scope, name, rate and algorithm share one counter. Defaults to the route.
        cost: Units one request consumes, or a callable returning them.
        algorithm: Defaults to ``"gcra"`` if ``burst`` is set, else to the plugin's ``algorithm``.
        burst: Capacity, for GCRA only. Defaults to the rate's amount.
        skip: Returns true when this limit does not apply to the request.
        before_auth: Enforce before app-level authentication.
        on_store_error: What to do when the store fails. Defaults to the plugin's ``on_store_error``.

    Raises:
        ImproperlyConfiguredException: If a value is invalid.
    """

    rate: str | RateFunc
    _: KW_ONLY
    name: str = ""
    key: KeyFunc | None = None
    scope: str | None = None
    cost: int | CostFunc = 1
    algorithm: Algorithm | None = None
    burst: int | None = None
    skip: SkipFunc | None = None
    before_auth: bool = False
    on_store_error: OnStoreError | None = None

    def __post_init__(self) -> None:
        """Validate the values and fill in the default name."""
        if self.algorithm is not None and self.algorithm not in get_args(Algorithm):
            _fail(f"unknown algorithm: {self.algorithm!r}")
        if self.on_store_error is not None and self.on_store_error not in get_args(OnStoreError):
            _fail(f"on_store_error must be 'allow' or 'deny', not {self.on_store_error!r}")
        if self.burst is not None:
            if self.algorithm not in (None, "gcra"):
                _fail(f"burst requires the gcra algorithm, not {self.algorithm!r}")
            if not _is_int(self.burst) or not 1 <= self.burst <= MAX_AMOUNT:
                _fail(f"burst must be an integer from 1 to {MAX_AMOUNT}, not {self.burst!r}")
            object.__setattr__(self, "algorithm", "gcra")

        if isinstance(self.rate, str):
            try:
                amount = parse_rate(self.rate).amount
            except ValueError as error:
                _fail(str(error))
            self._check_cost(self.burst or amount)
            default_name = self.rate.strip()
        else:
            self._check_cost(self.burst or MAX_AMOUNT)
            default_name = getattr(self.rate, "__name__", "")

        name = self.name or default_name
        # every lambda has the same name, so two of them would replace each other when layers merge
        if not name or name == "<lambda>":
            _fail(f"a name is required for the rate {self.rate!r}")
        if not (name.isascii() and name.isprintable()):
            _fail(f"name must be printable ASCII: {name!r}")
        object.__setattr__(self, "name", name)

    def _check_cost(self, capacity: int) -> None:
        """Check a static cost against the capacity, or the most it can be if only the request can tell."""
        if callable(self.cost):
            return
        if not _is_int(self.cost) or self.cost < 0:
            _fail(f"cost must be a callable or an integer of at least 0, not {self.cost!r}")
        if self.cost > capacity:
            _fail(f"cost {self.cost} can never pass a capacity of {capacity}")


@dataclass(frozen=True, init=False)
class Limits(PluginConfig):
    """The limits of one layer: app, router, controller or handler.

    Layers merge by name, ignoring case: the closest layer wins and other names are kept.

    Args:
        *limits: ``RateLimit`` instances, or strings of one or more rates separated by ``;`` or ``,``.
        replace: Drop the limits of the outer layers.

    Raises:
        ImproperlyConfiguredException: If there is no limit, a rate is invalid or a name is used twice.
    """

    # plugin_class is set by the plugin module, which imports this one

    limits: tuple[RateLimit, ...]
    replace: bool

    def __init__(self, *limits: str | RateLimit, replace: bool = False) -> None:
        if not limits and not replace:
            _fail("Limits needs at least one limit; use Limits.exempt() to remove limits")
        parsed: list[RateLimit] = []
        for limit in limits:
            if isinstance(limit, RateLimit):
                parsed.append(limit)
                continue
            try:
                rates = split_rates(limit)
            except ValueError as error:
                _fail(str(error))
            parsed.extend(RateLimit(rate) for rate in rates)

        names: set[str] = set()
        for limit in parsed:
            if limit.name.casefold() in names:
                _fail(f"duplicate limit name: {limit.name!r}")
            names.add(limit.name.casefold())

        object.__setattr__(self, "limits", tuple(parsed))
        object.__setattr__(self, "replace", replace)

    @classmethod
    def exempt(cls) -> Self:
        """Remove the outer limits without adding any. A closer layer may add limits again."""
        return cls(replace=True)

    @override
    def merge(self, outer: Limits) -> Self:
        """Combine with the layer above, which this one takes precedence over.

        Args:
            outer: The merged limits of the outer layers.

        Returns:
            The outer limits, overridden by name, followed by the new ones.
        """
        if self.replace:
            return self
        # a dict keeps the position of a key that is assigned again
        by_name = {limit.name.casefold(): limit for limit in (*outer.limits, *self.limits)}
        return type(self)(*by_name.values(), replace=outer.replace)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _fail(message: str) -> NoReturn:
    raise ImproperlyConfiguredException(message)
