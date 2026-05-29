"""Smoke tests for the litestar_ratelimit package skeleton and public API."""

import litestar_ratelimit
from litestar_ratelimit import RateLimit, RateLimitConfig


def test_version_is_exposed() -> None:
    assert isinstance(litestar_ratelimit.__version__, str)
    assert litestar_ratelimit.__version__


def test_public_api_is_exported() -> None:
    expected = {
        "RateLimit",
        "RateLimitConfig",
        "RateLimitExceededError",
        "RateLimitMiddleware",
        "remote_address",
        "__version__",
    }
    assert expected <= set(litestar_ratelimit.__all__)
    for name in expected:
        assert hasattr(litestar_ratelimit, name)


def test_all_is_a_sorted_tuple() -> None:
    assert isinstance(litestar_ratelimit.__all__, tuple)
    assert list(litestar_ratelimit.__all__) == sorted(litestar_ratelimit.__all__)


def test_canonical_usage_imports() -> None:
    config = RateLimitConfig(default_limit=RateLimit("10/minute"))
    # the middleware property yields a usable middleware instance
    assert config.middleware is not None
