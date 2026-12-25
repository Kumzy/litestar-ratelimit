"""Client identities, and the storage keys made from them."""

from __future__ import annotations

from hashlib import blake2b
from typing import TYPE_CHECKING

from litestar.exceptions import ImproperlyConfiguredException

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Any

    from litestar.connection import ASGIConnection

_MIN_SECRET_SIZE = 16


def remote_address(connection: ASGIConnection[Any, Any, Any, Any]) -> str:
    """Return the connection's client IP, or ``"unknown"`` when it is unavailable.

    This reads the peer address the server reports and never trusts ``X-Forwarded-For``;
    behind a proxy, use the server's proxy support.
    """
    client = connection.client
    return client.host if client and client.host else "unknown"


def secret_key(secret: str | bytes | None) -> bytes:
    """Validate the plugin's secret and make a BLAKE2b key of it, empty if there is none."""
    if secret is None:
        return b""
    key = secret.encode("utf-8", "surrogatepass") if isinstance(secret, str) else secret
    if not isinstance(key, bytes) or len(key) < _MIN_SECRET_SIZE:
        msg = f"secret must be str or bytes, of at least {_MIN_SECRET_SIZE} bytes"
        raise ImproperlyConfiguredException(msg)
    return key if len(key) <= blake2b.MAX_KEY_SIZE else blake2b(key).digest()


def storage_key(prefix: str, algorithm: str, parts: Iterable[str], *, secret: bytes) -> str:
    """Return the key a counter is stored under, which does not reveal ``parts``."""
    digest = blake2b(digest_size=16, key=secret)
    for part in parts:
        data = part.encode("utf-8", "surrogatepass")
        # the length tells ("a", "bc") from ("ab", "c")
        digest.update(b"%d:%b" % (len(data), data))
    return f"{prefix}:{algorithm}:{digest.hexdigest()}"
