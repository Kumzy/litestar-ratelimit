"""IETF ``RateLimit`` response headers (draft-ietf-httpapi-ratelimit-headers-11).

Emits the structured-field ``RateLimit-Policy`` (the quota policy) and
``RateLimit`` (the current state), plus ``Retry-After`` on rejection. All three
values are derived from a single ``reset_time`` so they stay consistent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from litestar_ratelimit.limits import RateLimit


def _sf_string(value: str) -> str:
    """Quote ``value`` as an RFC 8941 structured-field string."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def build_rate_limit_headers(
    *,
    limit: RateLimit,
    remaining: int,
    reset_seconds: int,
    rejected: bool,
) -> dict[str, str]:
    """Build the draft-11 ``RateLimit`` headers for one limit.

    Args:
        limit: The limit in effect (its primary item supplies quota and window).
        remaining: Requests left in the current window (clamped to ``>= 0``).
        reset_seconds: Whole seconds until the window resets.
        rejected: When ``True``, also emit ``Retry-After`` (429 responses).

    Returns:
        A mapping of header name to value, e.g.
        ``{"RateLimit-Policy": '"100/minute";q=100;w=60', "RateLimit": '"100/minute";r=42;t=37'}``.
    """
    name = _sf_string(limit.name)
    headers = {
        "RateLimit-Policy": f"{name};q={limit.amount};w={limit.window_seconds}",
        "RateLimit": f"{name};r={max(0, remaining)};t={reset_seconds}",
    }
    if rejected:
        headers["Retry-After"] = str(reset_seconds)
    return headers
