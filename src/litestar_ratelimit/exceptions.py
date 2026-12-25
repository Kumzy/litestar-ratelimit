"""Exceptions raised by the plugin."""

from __future__ import annotations

from typing import TYPE_CHECKING

from litestar.exceptions import TooManyRequestsException

if TYPE_CHECKING:
    from collections.abc import Sequence

    from litestar_ratelimit._engine import Decision


class RateLimitExceededException(TooManyRequestsException):
    """A request was refused by one or more limits.

    Args:
        decisions: The decisions of the limits that refused.
        headers: Headers of the response.
    """

    decisions: tuple[Decision, ...]
    """The decisions of the limits that refused."""

    def __init__(self, decisions: Sequence[Decision], *, headers: dict[str, str] | None = None) -> None:
        rates = ", ".join(decision.rate for decision in decisions)
        super().__init__(detail=f"Rate limit exceeded: {rates}", headers=headers)
        self.decisions = tuple(decisions)
