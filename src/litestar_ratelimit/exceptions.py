"""Rate-limit exceptions."""

from __future__ import annotations

from litestar.exceptions import TooManyRequestsException


class RateLimitExceededError(TooManyRequestsException):
    """Raised when a client exceeds its configured rate limit.

    Subclasses Litestar's :class:`TooManyRequestsException`, so it renders as an
    HTTP ``429`` response and carries any ``headers`` passed to it (``Retry-After``
    and the ``RateLimit`` informational headers).
    """
