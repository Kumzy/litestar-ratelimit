"""Where the state of the limits is kept."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from typing_extensions import override

from litestar_ratelimit import _algorithms
from litestar_ratelimit._store import Check, Outcome, Store

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

_SWEEP_INTERVAL = 60e6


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
