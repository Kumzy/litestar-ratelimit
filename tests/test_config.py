"""Unit tests for RateLimitConfig and the default key function."""

from types import SimpleNamespace
from typing import Any, cast

from litestar.connection import ASGIConnection

from litestar_ratelimit._keys import remote_address
from litestar_ratelimit.backends import InMemoryBackend
from litestar_ratelimit.config import RateLimitConfig
from litestar_ratelimit.limits import RateLimit
from litestar_ratelimit.middleware import RateLimitMiddleware


def _conn(host: str | None) -> ASGIConnection[Any, Any, Any, Any]:
    client = SimpleNamespace(host=host) if host is not None else None
    return cast("ASGIConnection[Any, Any, Any, Any]", SimpleNamespace(client=client))


def test_defaults() -> None:
    config = RateLimitConfig()
    assert config.default_limit is None
    assert isinstance(config.backend, InMemoryBackend)
    assert config.key_func is remote_address
    assert config.set_rate_limit_headers is True


def test_accepts_default_limit() -> None:
    limit = RateLimit("10/minute")
    assert RateLimitConfig(default_limit=limit).default_limit is limit


def test_middleware_property_returns_wired_instance() -> None:
    config = RateLimitConfig()
    middleware = config.middleware
    assert isinstance(middleware, RateLimitMiddleware)
    assert middleware.config is config


def test_remote_address_returns_client_host() -> None:
    assert remote_address(_conn("203.0.113.7")) == "203.0.113.7"


def test_remote_address_without_client_is_unknown() -> None:
    assert remote_address(_conn(None)) == "unknown"


async def test_key_for_resolves_sync_key_func() -> None:
    config = RateLimitConfig(key_func=lambda _conn: "sync-key")
    assert await config.key_for(_conn("x")) == "sync-key"


async def test_key_for_resolves_async_key_func() -> None:
    async def key_func(_conn: ASGIConnection[Any, Any, Any, Any]) -> str:
        return "async-key"

    config = RateLimitConfig(key_func=key_func)
    assert await config.key_for(_conn("x")) == "async-key"
