"""Typed rate-limit specifications.

Wraps the :mod:`limits` parser to turn human-friendly limit strings such as
``"100/minute"`` or ``"10/second;1000/hour"`` into a validated, fully-typed
value object.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import limits

if TYPE_CHECKING:
    from limits import RateLimitItem


@dataclass(frozen=True, slots=True)
class RateLimit:
    """A parsed, validated rate-limit specification.

    A spec may declare a single limit (``"100/minute"``) or several
    semicolon-separated limits (``"10/second;1000/hour"``). Every parsed limit
    is available via :attr:`items`; the convenience accessors (:attr:`item`,
    :attr:`amount`, :attr:`window_seconds`) describe the *primary* (first)
    declared limit.

    Args:
        spec: A ``limits``-style limit string, e.g. ``"100/minute"``.

    Raises:
        ValueError: If ``spec`` does not parse into at least one valid limit.
    """

    spec: str
    items: tuple[RateLimitItem, ...] = field(init=False, repr=False, compare=False)
    name: str = field(init=False)

    def __post_init__(self) -> None:
        """Parse and validate ``spec``, populating the derived fields."""
        spec = self.spec.strip()
        try:
            parsed = limits.parse_many(spec)
        except ValueError as exc:
            msg = f"invalid rate limit spec: {self.spec!r}"
            raise ValueError(msg) from exc
        object.__setattr__(self, "spec", spec)
        object.__setattr__(self, "items", tuple(parsed))
        object.__setattr__(self, "name", spec)

    @property
    def item(self) -> RateLimitItem:
        """The primary (first declared) limit item."""
        return self.items[0]

    @property
    def amount(self) -> int:
        """Maximum number of requests permitted within the primary window."""
        return self.items[0].amount

    @property
    def window_seconds(self) -> int:
        """Length of the primary limit's window, in seconds."""
        return self.items[0].get_expiry()
