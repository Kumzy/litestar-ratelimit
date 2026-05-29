"""Tests for IETF draft-11 RateLimit headers and the 429 response."""

from litestar import Litestar, get
from litestar.testing import AsyncTestClient

from litestar_ratelimit.config import RateLimitConfig
from litestar_ratelimit.exceptions import RateLimitExceededError
from litestar_ratelimit.headers import build_rate_limit_headers
from litestar_ratelimit.limits import RateLimit

# --- unit: build_rate_limit_headers (deterministic) ---


def test_build_headers_success_format() -> None:
    headers = build_rate_limit_headers(limit=RateLimit("100/minute"), remaining=42, reset_seconds=37, rejected=False)
    assert headers == {
        "RateLimit-Policy": '"100/minute";q=100;w=60',
        "RateLimit": '"100/minute";r=42;t=37',
    }


def test_build_headers_rejected_adds_retry_after() -> None:
    headers = build_rate_limit_headers(limit=RateLimit("100/minute"), remaining=0, reset_seconds=37, rejected=True)
    assert headers["Retry-After"] == "37"
    assert headers["RateLimit"] == '"100/minute";r=0;t=37'


def test_build_headers_clamps_negative_remaining() -> None:
    headers = build_rate_limit_headers(limit=RateLimit("5/second"), remaining=-3, reset_seconds=1, rejected=False)
    assert headers["RateLimit"] == '"5/second";r=0;t=1'


def test_rate_limit_exceeded_error_is_429() -> None:
    assert RateLimitExceededError().status_code == 429


# --- integration: headers on real responses ---


def _app(*, headers_enabled: bool = True) -> Litestar:
    @get("/r")
    async def route() -> dict[str, bool]:
        return {"ok": True}

    config = RateLimitConfig(default_limit=RateLimit("2/minute"), set_rate_limit_headers=headers_enabled)
    return Litestar(route_handlers=[route], middleware=[config.middleware])


async def test_success_response_has_rate_limit_headers() -> None:
    async with AsyncTestClient(app=_app()) as client:
        response = await client.get("/r")
        assert response.status_code == 200
        assert response.headers["RateLimit-Policy"] == '"2/minute";q=2;w=60'
        assert "retry-after" not in response.headers
        # first request consumes 1 of 2 -> remaining 1
        assert response.headers["RateLimit"].startswith('"2/minute";r=1;t=')


async def test_429_response_has_retry_after_and_consistent_reset() -> None:
    async with AsyncTestClient(app=_app()) as client:
        await client.get("/r")
        await client.get("/r")
        response = await client.get("/r")  # 3rd request exceeds 2/minute
        assert response.status_code == 429
        retry_after = response.headers["Retry-After"]
        assert 0 < int(retry_after) <= 60
        rate_limit = response.headers["RateLimit"]
        assert rate_limit.startswith('"2/minute";r=0;t=')
        assert response.headers["RateLimit-Policy"] == '"2/minute";q=2;w=60'
        # the reset (t) and Retry-After derive from one reset_time -> identical
        assert rate_limit.rsplit("t=", 1)[1] == retry_after


async def test_headers_can_be_disabled() -> None:
    async with AsyncTestClient(app=_app(headers_enabled=False)) as client:
        ok_response = await client.get("/r")
        assert "ratelimit" not in ok_response.headers
        assert "ratelimit-policy" not in ok_response.headers

        await client.get("/r")
        blocked = await client.get("/r")
        assert blocked.status_code == 429
        # Retry-After remains (essential for 429); informational headers are suppressed
        assert "retry-after" in blocked.headers
        assert "ratelimit" not in blocked.headers
