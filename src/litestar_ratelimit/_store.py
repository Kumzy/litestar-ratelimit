"""The interface between the engine and the stores."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from litestar_ratelimit.limits import Algorithm


@dataclass(frozen=True, slots=True)
class Check:
    """One limit to test for one client."""

    key: str
    algorithm: Algorithm
    amount: int
    window: int
    """In seconds."""
    capacity: int
    """The most that can be used at once: ``amount``, or the burst for GCRA."""
    cost: int


@dataclass(frozen=True, slots=True)
class Outcome:
    """The answer to a ``Check``. Times are in seconds, rounded up to a millisecond."""

    allowed: bool
    """Whether the cost of this check fits, whatever the other checks say."""
    remaining: int
    replenish_after: float | None
    """Time until ``remaining`` next rises, or ``None`` at full quota."""
    retry_after: float | None
    """Time until the check can pass, or ``None`` if it is allowed or can never pass."""


class StoreError(Exception):
    """The backend failed or took too long."""


class Store(ABC):
    """Keeps the state of every limit."""

    @abstractmethod
    async def apply(self, checks: Sequence[Check], *, consume: bool) -> list[Outcome]:
        """Evaluate every check, then consume all of them if ``consume`` is true and all are allowed.

        If they are consumed, the outcomes describe the state after it. Otherwise nothing changes and they
        describe the current state. The keys must be distinct.
        """

    @abstractmethod
    async def reset(self, key: str) -> None:
        """Forget the state of ``key``."""

    @abstractmethod
    async def close(self) -> None:
        """Release the resources the store owns."""
