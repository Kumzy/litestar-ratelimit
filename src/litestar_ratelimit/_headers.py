"""Response headers, following draft-ietf-httpapi-ratelimit-headers-12."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from litestar_ratelimit._rate import parse_rate

if TYPE_CHECKING:
    from collections.abc import Sequence

    from litestar_ratelimit._engine import Decision


def rate_limit_headers(decisions: Sequence[Decision]) -> dict[str, str]:
    """Return ``RateLimit-Policy`` and ``RateLimit``, with one entry per decision, or nothing without decisions."""
    if not decisions:
        return {}
    policies: list[str] = []
    states: list[str] = []
    for decision in decisions:
        name = _quote(decision.name)
        rate = parse_rate(decision.rate)
        policies.append(f"{name};q={rate.amount};w={rate.window}")
        window = "" if decision.replenish_after is None else f";w={math.ceil(decision.replenish_after)}"
        states.append(f"{name};a={decision.remaining}{window}")
    return {"RateLimit-Policy": ", ".join(policies), "RateLimit": ", ".join(states)}


def retry_after(refused: Sequence[Decision]) -> str | None:
    """Return ``Retry-After`` for the decisions that refused, or ``None`` if one of them can never pass."""
    waits = [decision.retry_after for decision in refused if decision.retry_after is not None]
    if len(waits) < len(refused):
        return None
    return str(max(1, math.ceil(max(waits))))


def _quote(text: str) -> str:
    """Format printable ASCII as a structured field string (RFC 9651)."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
