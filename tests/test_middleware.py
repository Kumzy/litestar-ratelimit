"""Tests for RateLimitMiddleware: per-layer opt resolution and enforcement."""

from litestar import Controller, Litestar, Router, get
from litestar.testing import AsyncTestClient

from litestar_ratelimit.config import RateLimitConfig
from litestar_ratelimit.limits import RateLimit


async def _statuses(client: AsyncTestClient[Litestar], path: str, count: int) -> list[int]:
    statuses: list[int] = []
    for _ in range(count):
        response = await client.get(path)
        statuses.append(response.status_code)
    return statuses


@get("/top")
async def top() -> dict[str, bool]:
    return {"ok": True}


@get("/exempt", opt={"rate_limit": None})
async def exempt() -> dict[str, bool]:
    return {"ok": True}


@get("/router-level")
async def router_level() -> dict[str, bool]:
    return {"ok": True}


class Items(Controller):
    path = "/items"
    opt = {"rate_limit": RateLimit("5/minute")}  # noqa: RUF012  (Litestar controller opt is a class-level mapping)

    @get("/inherit")
    async def inherit(self) -> dict[str, bool]:
        return {"ok": True}

    @get("/override", opt={"rate_limit": RateLimit("2/minute")})
    async def override(self) -> dict[str, bool]:
        return {"ok": True}


def _layered_app() -> Litestar:
    router = Router(path="/api", route_handlers=[router_level, Items], opt={"rate_limit": RateLimit("7/minute")})
    config = RateLimitConfig(default_limit=RateLimit("10/minute"))
    return Litestar(
        route_handlers=[top, exempt, router],
        middleware=[config.middleware],
        opt={"rate_limit": RateLimit("8/minute")},
    )


async def test_handler_opt_overrides_all_outer_layers() -> None:
    async with AsyncTestClient(app=_layered_app()) as client:
        assert await _statuses(client, "/api/items/override", 3) == [200, 200, 429]


async def test_controller_opt_applies_when_handler_does_not_override() -> None:
    async with AsyncTestClient(app=_layered_app()) as client:
        assert await _statuses(client, "/api/items/inherit", 6) == [200] * 5 + [429]


async def test_router_opt_applies() -> None:
    async with AsyncTestClient(app=_layered_app()) as client:
        assert await _statuses(client, "/api/router-level", 8) == [200] * 7 + [429]


async def test_app_level_opt_applies() -> None:
    async with AsyncTestClient(app=_layered_app()) as client:
        assert await _statuses(client, "/top", 9) == [200] * 8 + [429]


async def test_exempt_route_is_never_limited() -> None:
    async with AsyncTestClient(app=_layered_app()) as client:
        assert await _statuses(client, "/exempt", 20) == [200] * 20


async def test_falls_back_to_config_default_limit() -> None:
    @get("/plain")
    async def plain() -> dict[str, bool]:
        return {"ok": True}

    config = RateLimitConfig(default_limit=RateLimit("2/minute"))
    app = Litestar(route_handlers=[plain], middleware=[config.middleware])
    async with AsyncTestClient(app=app) as client:
        assert await _statuses(client, "/plain", 3) == [200, 200, 429]


async def test_no_limit_when_default_none_and_no_opt() -> None:
    @get("/free")
    async def free() -> dict[str, bool]:
        return {"ok": True}

    config = RateLimitConfig()  # default_limit is None
    app = Litestar(route_handlers=[free], middleware=[config.middleware])
    async with AsyncTestClient(app=app) as client:
        assert await _statuses(client, "/free", 5) == [200] * 5


async def test_unmatched_path_bypasses_with_404() -> None:
    config = RateLimitConfig(default_limit=RateLimit("1/minute"))
    app = Litestar(route_handlers=[top], middleware=[config.middleware])
    async with AsyncTestClient(app=app) as client:
        assert (await client.get("/does-not-exist")).status_code == 404


async def test_invalid_opt_value_type_is_a_server_error() -> None:
    # A misconfigured opt (not RateLimit/str/None) raises TypeError in the
    # middleware, which Litestar surfaces as a 500.
    @get("/bad", opt={"rate_limit": 123})
    async def bad() -> dict[str, bool]:
        return {"ok": True}

    config = RateLimitConfig()
    app = Litestar(route_handlers=[bad], middleware=[config.middleware])
    async with AsyncTestClient(app=app, raise_server_exceptions=False) as client:
        assert (await client.get("/bad")).status_code == 500


async def test_str_opt_value_is_coerced_to_ratelimit() -> None:
    @get("/str-limit", opt={"rate_limit": "2/minute"})
    async def str_limit() -> dict[str, bool]:
        return {"ok": True}

    config = RateLimitConfig()
    app = Litestar(route_handlers=[str_limit], middleware=[config.middleware])
    async with AsyncTestClient(app=app) as client:
        assert await _statuses(client, "/str-limit", 3) == [200, 200, 429]
