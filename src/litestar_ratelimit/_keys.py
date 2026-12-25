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

    This reads the peer address the server reports and never trusts ``X-Forwarded-For``;
    behind a proxy, use the server's proxy support.
    """
    client = connection.client
    return client.host if client and client.host else "unknown"
