"""Parsing of rate strings such as ``"10/minute"`` or ``"5 per 2 hours"``."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86_400, "week": 604_800}
# Absurd values would overflow in the stores
MAX_AMOUNT = 1_000_000_000
_MAX_DAYS = 366
# ASCII, so that look-alikes such as the long s or non-Latin digits do not match
_RATE = re.compile(
    rf"\s*([0-9]+)\s*(?:/|per)\s*(?:([0-9]+)\s*)?({'|'.join(_SECONDS)})s?\s*",
    re.ASCII | re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Rate:
    """``amount`` hits per ``window`` seconds."""

    amount: int
    window: int


@lru_cache(maxsize=1024)
def parse_rate(text: str) -> Rate:
    """Parse exactly one rate, raising ``ValueError`` if ``text`` is not one."""
    match = _RATE.fullmatch(text)
    if match:
        count, multiple, unit = match.groups()
        rate = Rate(int(count), int(multiple or 1) * _SECONDS[unit.lower()])
        if rate.amount > MAX_AMOUNT or rate.window > _MAX_DAYS * _SECONDS["day"]:
            msg = f"rate too large: {text!r}, the most is {MAX_AMOUNT} per {_MAX_DAYS} days"
            raise ValueError(msg)
        if rate.amount and rate.window:
            return rate
    msg = f"invalid rate: {text!r}"
    raise ValueError(msg)


def split_rates(text: str) -> list[str]:
    """Split a ``;`` or ``,`` separated string of rates, raising ``ValueError`` on an empty part."""
    parts = [part.strip() for part in re.split("[;,]", text)]
    if not all(parts):
        msg = f"empty rate in {text!r}"
        raise ValueError(msg)
    return parts
