"""Smoke tests for the public API."""

import litestar_ratelimit


def test_version_is_exposed() -> None:
    assert litestar_ratelimit.__version__


def test_public_api_is_exactly_these_names() -> None:
    assert litestar_ratelimit.__all__ == (
        "Algorithm",
        "CostFunc",
        "Decision",
        "KeyFunc",
        "Limits",
        "MemoryStore",
        "OnStoreError",
        "RateFunc",
        "RateLimit",
        "RateLimitExceededException",
        "RateLimitPlugin",
        "RateLimiter",
        "RedisStore",
        "SkipFunc",
        "__version__",
        "remote_address",
    )
    for name in litestar_ratelimit.__all__:
        assert hasattr(litestar_ratelimit, name)
