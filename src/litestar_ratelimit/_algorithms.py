"""The four algorithms, as pure functions over a small state.

``_redis.lua`` repeats this arithmetic and must give identical results. So times are floats in whole microseconds,
and only operations that Lua 5.1 has are used, in an explicit order.

An empty state is a fresh one. Otherwise it is:

- fixed window: ``(start, used)``, the window starting at its first hit;
- moving window: the time of every hit, oldest first, one entry per unit of cost;
- sliding window: ``(start, previous, current)``, ``start`` being that of the current window, aligned to the clock;
- GCRA: ``(time, backlog)``, the backlog at that time. The theoretical arrival time is ``time + backlog / amount``.

The GCRA backlog and the sliding window's fading hits are counted in units of ``1 / window`` hit, with the window in
microseconds. One hit is then ``window`` units, and ``rate`` units drain per microsecond: both whole numbers, even when
the interval between hits is not. An arrival time stored as a double would drift, as it only resolves 0.25 us.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from typing import TYPE_CHECKING, TypeAlias

if TYPE_CHECKING:
    from litestar_ratelimit._store import Check

State: TypeAlias = tuple[float, ...]

# Units are exact below 2**53, about 9e15. Above that (100,000 per day), each operation may be off by 1.1e-16 of the
# largest value involved. This covers the ten or so between a refusal and its retry, which must not be refused by noise.
# It is far less than a hit (for any capacity below 1e14) and, in time, than a microsecond (for any quota that refills
# within 15 years).
_TOLERANCE = 2e-15


def advance(check: Check, state: State, now: float) -> State:
    """Bring a stored state to ``now``, dropping what has expired."""
    window = check.window * 1e6
    match check.algorithm:
        case "fixed-window":
            return state if state and now < state[0] + window else (now, 0.0)
        case "moving-window":
            return state[bisect_right(state, now - window) :]
        case "sliding-window":
            start = math.floor(now / window) * window
            if not state or state[0] + window < start:
                return (start, 0.0, 0.0)
            # also when the clock went back to before the stored window
            return state if state[0] >= start else (start, state[2], 0.0)
        case "gcra":
            if not state:
                return (now, 0.0)
            return (now, max(0.0, state[1] - (now - state[0]) * check.amount))


def remaining(check: Check, state: State, now: float) -> int:
    """Return how many hits fit now. ``state`` must be up to date."""
    window = check.window * 1e6
    match check.algorithm:
        case "fixed-window":
            used = state[1]
        case "moving-window":
            used = len(state)
        case "sliding-window":
            start, previous, current = state
            used = current + _hits(previous * (start + window - now), previous, window)
        case "gcra":
            used = _hits(state[1], check.capacity, window)
    # a clock that went back can make the usage exceed the capacity
    return max(0, int(check.capacity - used))


def _hits(units: float, most: float, window: float) -> int:
    """Convert units to hits, rounded up. ``most`` is the largest number of hits that the units can stand for."""
    return math.ceil((units - most * window * _TOLERANCE) / window)


def wait(check: Check, state: State, now: float, cost: int) -> float:
    """Return the seconds until ``cost`` fits, rounded up to a millisecond.

    ``state`` must be up to date, and ``cost`` more than what remains but not more than the capacity.
    """
    window = check.window * 1e6
    room = check.capacity - cost
    match check.algorithm:
        case "fixed-window":
            delay = state[0] + window - now
        case "moving-window":
            delay = state[len(state) - room - 1] + window - now
        case "sliding-window":
            start, previous, current = state
            left = start + window - now
            if current <= room:
                # enough of the previous window has to fade
                delay = (previous * left - (room - current) * window) / previous
            else:
                # the current window has to become the previous one, then fade until only `room` is left
                delay = left + (current - room) * window / current
        case "gcra":
            delay = (state[1] - room * window) / check.amount
    return math.ceil(delay / 1000) / 1000


def consume(check: Check, state: State, now: float) -> State:
    """Add the cost of ``check`` to ``state``, which must be up to date."""
    match check.algorithm:
        case "fixed-window":
            return (state[0], state[1] + check.cost)
        case "moving-window":
            # the log must stay sorted, even if the clock went back
            return state + (max(now, state[-1]) if state else now,) * check.cost
        case "sliding-window":
            return (state[0], state[1], state[2] + check.cost)
        case "gcra":
            return (now, state[1] + check.cost * (check.window * 1e6))


def expiry(check: Check, state: State) -> float:
    """Return when a state that was just consumed from becomes the same as a fresh one."""
    window = check.window * 1e6
    match check.algorithm:
        case "fixed-window":
            return state[0] + window
        case "moving-window":
            return state[-1] + window
        case "sliding-window":
            return state[0] + 2 * window
        case "gcra":
            return state[0] + state[1] / check.amount
