"""Key-extraction functions for rate limiting.

A key function maps an incoming connection to the identity that quota is
tracked against (an IP address by default). It may be sync or async.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Any

    from litestar.connection import ASGIConnection


def remote_address(connection: ASGIConnection[Any, Any, Any, Any]) -> str:
    """Return the connection's client IP, or ``"unknown"`` when it is unavailable.

    Note: this reads the socket peer only and never trusts ``X-Forwarded-For``;
    proxy-aware key functions are an opt-in feature of a later chapter.
    """
    client = connection.client
    return client.host if client is not None else "unknown"
