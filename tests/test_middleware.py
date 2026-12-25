"""Enforcement on requests, through real Litestar apps."""

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, NoReturn

import pytest
from litestar import Controller, Litestar, MediaType, Request, Response, Router, WebSocket, asgi, get, head, post, route
from litestar import websocket as websocket_handler
from litestar.connection import ASGIConnection
from litestar.di import TypeDependency
from litestar.enums import HttpMethod
from litestar.exceptions import HTTPException, LitestarWarning
from litestar.params import FromPath
from litestar.response import Redirect
from litestar.security.jwt import JWTAuth, Token
from litestar.testing import AsyncTestClient
from litestar.types import ASGIApp, Receive, Scope, Send
from redis.asyncio import Redis
from typing_extensions import override

from litestar_ratelimit import (
    Limits,
    MemoryStore,
    RateLimit,
    RateLimiter,
    RateLimitExceededException,
    RateLimitPlugin,
    RedisStore,
)
from litestar_ratelimit._store import Check, Outcome, StoreError


class FrozenStore(MemoryStore):
    """A working store whose time stands still, at the start of a window, and which counts its calls."""

    def __init__(self) -> None:
        super().__init__(_clock=lambda: 1.8e15)
        self.calls = 0

    @override
    async def apply(self, checks: Sequence[Check], *, consume: bool) -> list[Outcome]:
        self.calls += 1
        return await super().apply(checks, consume=consume)


class BrokenStore(MemoryStore):
    @override
    async def apply(self, checks: Sequence[Check], *, consume: bool) -> list[Outcome]:
        msg = "down"
        raise StoreError(msg)


def client_for(
    *handlers: Any, limits: str | RateLimit | Limits | None = None, options: dict[str, Any] | None = None, **app: Any
) -> AsyncTestClient[Litestar]:
    """Return a client of an app with the plugin, and optionally limits on the app layer."""
    if limits is not None:
        app["plugin_configs"] = [limits if isinstance(limits, Limits) else Limits(limits)]
    merged: dict[str, Any] = {"store": FrozenStore(), "algorithm": "fixed-window", **(options or {})}
    plugin = RateLimitPlugin(**merged)
    return AsyncTestClient(Litestar(handlers, plugins=[plugin], openapi_config=None, **app))


async def statuses(
    client: AsyncTestClient[Litestar], path: str, count: int, method: str = "GET", **options: Any
) -> list[int]:
    return [(await client.request(method, path, **options)).status_code for _ in range(count)]


def by_header(request: Request[Any, Any, Any]) -> str:
    return request.headers.get("x-client", "anonymous")


@get("/", sync_to_thread=False)
def index() -> str:
    return "ok"


@get("/other", sync_to_thread=False)
def other() -> str:
    return "ok"


# --- layers


class Items(Controller):
    path = "/items"
    plugin_configs = (Limits(RateLimit("3/minute", name="main")),)

    @get("/inherit", sync_to_thread=False)
    def inherit(self) -> str:
        return "ok"

    @get("/override", plugin_configs=[Limits(RateLimit("2/minute", name="main"))], sync_to_thread=False)
    def override_(self) -> str:
        return "ok"

    @get("/add", plugin_configs=[Limits("1/hour")], sync_to_thread=False)
    def add(self) -> str:
        return "ok"

    @get("/replace", plugin_configs=[Limits("6/minute", replace=True)], sync_to_thread=False)
    def replace(self) -> str:
        return "ok"

    @get("/exempt", plugin_configs=[Limits.exempt()], sync_to_thread=False)
    def exempt(self) -> str:
        return "ok"


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/", 5),
        ("/api/other", 4),
        ("/api/items/inherit", 3),
        ("/api/items/override", 2),
        ("/api/items/add", 1),
        ("/api/items/replace", 6),
        ("/api/items/exempt", 8),
    ],
)
async def test_limits_on_every_layer(path: str, allowed: int) -> None:
    router = Router("/api", route_handlers=[other, Items], plugin_configs=[Limits(RateLimit("4/minute", name="main"))])
    async with client_for(index, router, limits=RateLimit("5/minute", name="main")) as client:
        assert await statuses(client, path, 8) == [200] * allowed + [429] * (8 - allowed)


async def test_every_limit_is_enforced_and_a_refusal_consumes_nothing() -> None:
    async with client_for(index, limits="5/minute;2/hour") as client:
        assert await statuses(client, "/", 2) == [200, 200]
        for _ in range(4):
            refused = await client.get("/")
            assert refused.status_code == 429
            assert refused.headers["ratelimit"] == '"5/minute";a=3;w=60, "2/hour";a=0;w=3600'


async def test_a_route_without_limits_costs_no_store_call() -> None:
    store = FrozenStore()
    async with client_for(index, options={"store": store}) as client:
        response = await client.get("/")
        assert response.status_code == 200
        assert "ratelimit" not in response.headers
    assert store.calls == 0


# --- which requests share a counter


async def test_routes_with_equal_limits_do_not_share() -> None:
    async with client_for(index, other, limits="1/minute") as client:
        assert await statuses(client, "/", 2) == [200, 429]
        assert await statuses(client, "/other", 2) == [200, 429]


async def test_methods_of_one_path_do_not_share() -> None:
    @post("/", sync_to_thread=False)
    def create() -> None: ...

    async with client_for(index, create, limits="1/minute") as client:
        assert await statuses(client, "/", 2) == [200, 429]
        assert await statuses(client, "/", 1, method="POST") == [201]


async def test_path_parameters_share_the_counter_of_their_route() -> None:
    @get("/users/{user_id:int}", sync_to_thread=False)
    def user(user_id: FromPath[int]) -> int:
        return user_id

    async with client_for(user, limits="1/minute") as client:
        assert (await client.get("/users/1")).status_code == 200
        assert (await client.get("/users/2")).status_code == 429


async def test_a_scope_is_shared_by_routes() -> None:
    async with client_for(index, other, limits=RateLimit("1/minute", scope="all")) as client:
        assert await statuses(client, "/", 1) == [200]
        assert await statuses(client, "/other", 1) == [429]


async def test_the_injected_limiter_shares_only_the_scope_the_user_gave() -> None:
    shared = RateLimit("5/minute", scope="reports", name="shared")
    default = RateLimit("5/minute", scope="default", name="default")
    unscoped = RateLimit("5/minute", name="unscoped")

    @get("/", plugin_configs=[Limits(shared, default, unscoped)])
    async def handler(limiter: TypeDependency[RateLimiter]) -> list[int]:
        return [
            (await limiter.peek(limit, "ann")).remaining
            for limit in (shared, default, RateLimit("5/minute", name="default"), unscoped)
        ]

    async with client_for(handler, options={"key": lambda _: "ann"}) as client:
        assert (await client.get("/")).json() == [4, 4, 4, 5]


@pytest.mark.parametrize("scope", ["GET /", "GET/", "/", "GET"])
async def test_a_given_scope_never_meets_the_scope_of_a_route(scope: str) -> None:
    named = RateLimit("1/minute", name="n", scope=scope)

    @get("/other", plugin_configs=[Limits(named)], sync_to_thread=False)
    def scoped() -> None: ...

    @get("/", plugin_configs=[Limits(RateLimit("1/minute", name="n"))], sync_to_thread=False)
    def unscoped() -> None: ...

    async with client_for(scoped, unscoped) as client:
        assert await statuses(client, "/other", 1) == [200]
        assert await statuses(client, "/", 1) == [200]


async def test_clients_without_an_address_share_one_counter() -> None:
    def without_client(app: ASGIApp) -> ASGIApp:
        async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
            scope["client"] = None
            await app(scope, receive, send)

        return middleware

    async with client_for(index, limits="1/minute", middleware=[without_client]) as client:
        assert await statuses(client, "/", 2) == [200, 429]


# --- callables


async def test_the_key_of_the_plugin_and_of_the_limit() -> None:
    async def constant(_: Request[Any, Any, Any]) -> str:
        return "everyone"

    limits = Limits("2/minute", RateLimit("3/hour", key=constant))
    async with client_for(index, limits=limits, options={"key": by_header}) as client:
        assert await statuses(client, "/", 3, headers={"x-client": "a"}) == [200, 200, 429]
        assert await statuses(client, "/", 2, headers={"x-client": "b"}) == [200, 429]


async def test_a_dynamic_rate_can_change_or_not_limit() -> None:
    async def by_plan(request: Request[Any, Any, Any]) -> str | None:
        return {"free": "1/minute", "pro": "2/minute"}.get(request.headers["plan"])

    async with client_for(index, limits=RateLimit(by_plan)) as client:
        assert await statuses(client, "/", 2, headers={"plan": "free"}) == [200, 429]
        assert await statuses(client, "/", 3, headers={"plan": "pro"}) == [200, 200, 429]
        unlimited = await client.get("/", headers={"plan": "staff"})
        assert unlimited.status_code == 200
        assert "ratelimit" not in unlimited.headers
        refused = await client.get("/", headers={"plan": "free"})
        assert refused.headers["ratelimit-policy"] == '"by_plan";q=1;w=60'


async def test_a_dynamic_cost() -> None:
    def cost(request: Request[Any, Any, Any]) -> int:
        return int(request.query_params["n"])

    async with client_for(index, limits=RateLimit("5/minute", cost=cost)) as client:
        assert (await client.get("/?n=4")).headers["ratelimit"] == '"5/minute";a=1;w=60'
        assert (await client.get("/?n=2")).headers["retry-after"] == "60"
        assert (await client.get("/?n=0")).status_code == 200
        never = await client.get("/?n=6")
        assert never.status_code == 429
        assert "retry-after" not in never.headers


async def test_skip_of_a_limit_and_of_the_plugin() -> None:
    calls: list[str] = []

    def skip_all(request: Request[Any, Any, Any]) -> bool:
        calls.append("plugin")
        return "internal" in request.headers

    async def skip_one(request: Request[Any, Any, Any]) -> bool:
        calls.append("limit")
        return "trusted" in request.headers

    limits = Limits(RateLimit("1/minute", skip=skip_one), "4/minute")
    async with client_for(index, limits=limits, options={"skip": skip_all}) as client:
        assert await statuses(client, "/", 2, headers={"internal": "1"}) == [200, 200]
        assert calls == ["plugin", "plugin"]
        assert await statuses(client, "/", 2, headers={"trusted": "1"}) == [200, 200]
        assert await statuses(client, "/", 2) == [200, 429]
        assert calls[2:4] == ["plugin", "limit"]


async def test_a_skipped_limit_evaluates_nothing_else() -> None:
    def fail(_: Request[Any, Any, Any]) -> NoReturn:
        pytest.fail("called for a skipped limit")

    limit = RateLimit(fail, name="n", key=fail, cost=fail, skip=lambda _: True)
    async with client_for(index, limits=limit) as client:
        assert await statuses(client, "/", 1) == [200]


async def test_a_callable_may_read_the_body() -> None:
    async def by_email(request: Request[Any, Any, Any]) -> str:
        email: str = (await request.json())["email"]
        return email

    @post("/", plugin_configs=[Limits(RateLimit("1/minute", key=by_email))])
    async def login(request: Request[Any, Any, Any]) -> Any:
        return await request.json()

    async with client_for(login) as client:
        assert (await client.post("/", json={"email": "a"})).json() == {"email": "a"}
        assert (await client.post("/", json={"email": "a"})).status_code == 429
        assert (await client.post("/", json={"email": "b"})).status_code == 201


@pytest.mark.parametrize("layer", ["app", "router"])
async def test_callables_get_the_request_class_of_the_handler(layer: str) -> None:
    class CustomRequest(Request[Any, Any, Any]):
        identity = "custom"

    seen: list[object] = []

    def key(request: Request[Any, Any, Any]) -> str:
        seen.append(request)
        return "x"

    router = Router("/", route_handlers=[index], request_class=CustomRequest if layer == "router" else None)
    app_class = CustomRequest if layer == "app" else None
    async with client_for(router, limits=RateLimit("1/minute", key=key), request_class=app_class) as client:
        assert (await client.get("/")).status_code == 200
    assert isinstance(seen[0], CustomRequest)


async def test_each_path_of_a_handler_counts_separately() -> None:
    @get(["/a", "/b"])
    async def handler() -> None: ...

    async with client_for(handler, limits="1/minute") as client:
        assert await statuses(client, "/a", 2) == [200, 429]
        assert await statuses(client, "/b", 2) == [200, 429]


async def test_openapi_pages_are_limited_unless_skipped() -> None:
    def plugin(**options: Any) -> RateLimitPlugin:
        return RateLimitPlugin(algorithm="fixed-window", **options)

    limits = [Limits("1/minute")]
    async with AsyncTestClient(Litestar([index], plugins=[plugin()], plugin_configs=limits)) as client:
        assert await statuses(client, "/schema/openapi.json", 2) == [200, 429]
    skipping = plugin(skip=lambda request: request.url.path.startswith("/schema"))
    async with AsyncTestClient(Litestar([index], plugins=[skipping], plugin_configs=limits)) as client:
        assert await statuses(client, "/schema/openapi.json", 2) == [200, 200]


async def test_routes_registered_later_are_limited() -> None:
    @get("/late", plugin_configs=[Limits("1/minute")])
    async def handler() -> None: ...

    client = client_for()
    with pytest.warns(LitestarWarning, match="discouraged"):
        client.app.register(handler)
    async with client:
        assert await statuses(client, "/late", 2) == [200, 429]


def returning(value: object) -> Callable[[Request[Any, Any, Any]], Any]:
    def func(_: Request[Any, Any, Any]) -> Any:
        return value

    return func


def raising(_: Request[Any, Any, Any]) -> NoReturn:
    msg = "broken callable"
    raise OSError(msg)


async def raising_async(_: Request[Any, Any, Any]) -> NoReturn:
    msg = "broken callable"
    raise TimeoutError(msg)


@pytest.mark.parametrize(
    ("options", "error", "message"),
    [
        ({"key": returning(None)}, TypeError, "key of 'n' must return a str, not NoneType"),
        ({"key": returning(42)}, TypeError, "key of 'n' must return a str, not int"),
        ({"key": raising}, OSError, "broken callable"),
        ({"key": raising_async}, TimeoutError, "broken callable"),
        ({"skip": raising}, OSError, "broken callable"),
        ({"cost": returning(value=True)}, ValueError, "cost of 'n'"),
        ({"cost": returning(0.5)}, ValueError, "cost of 'n'"),
        ({"cost": returning(-1)}, ValueError, "cost of 'n'"),
        ({"rate": returning("nope")}, ValueError, "invalid rate: 'nope'"),
    ],
)
async def test_errors_of_callables_are_not_store_failures(
    options: dict[str, Any], error: type[Exception], message: str, caplog: pytest.LogCaptureFixture
) -> None:
    caught: list[Exception] = []

    def remember(exc: Exception, _: Scope) -> None:
        caught.append(exc)

    merged: dict[str, Any] = {"rate": "5/minute", "name": "n", **options}
    limit = RateLimit(**merged)
    async with client_for(index, limits=limit, after_exception=[remember]) as client:
        assert (await client.get("/")).status_code == 500
    assert [type(exc) for exc in caught] == [error]
    assert message in str(caught[0])
    assert "store failed" not in caplog.text


# --- authentication


@dataclass
class User:
    name: str


def with_auth(*handlers: Any, **options: Any) -> tuple[AsyncTestClient[Litestar], JWTAuth[User, Token]]:
    def retrieve(token: Token, _: ASGIConnection[Any, Any, Any, Any]) -> User:
        return User(token.sub)

    auth = JWTAuth[User, Token](token_secret="s" * 32, retrieve_user_handler=retrieve)
    return client_for(*handlers, on_app_init=[auth.on_app_init], **options), auth


def by_user(request: Request[User, Token, Any]) -> str:
    return request.user.name


async def test_a_flood_of_bad_tokens_reaches_the_early_limit_only() -> None:
    limits = Limits(RateLimit("3/minute", before_auth=True), RateLimit("1/minute", key=by_user))
    client, auth = with_auth(index, limits=limits)
    async with client:
        bad = {"Authorization": "Bearer nonsense"}
        assert await statuses(client, "/", 2, headers=bad) == [401, 401]
        # the late limit saw none of these
        good = {"Authorization": f"Bearer {auth.create_token('ann')}"}
        assert await statuses(client, "/", 2, headers=good) == [200, 429]
        assert await statuses(client, "/", 2, headers=bad) == [429, 429]


async def test_users_with_one_address_are_limited_apart() -> None:
    client, auth = with_auth(index, limits=RateLimit("1/minute", key=by_user))
    async with client:
        for name in ("ann", "bob"):
            headers = {"Authorization": f"Bearer {auth.create_token(name)}"}
            assert await statuses(client, "/", 2, headers=headers) == [200, 429]


async def test_an_early_limit_cannot_use_the_user() -> None:
    caught: list[Exception] = []

    def remember(exc: Exception, _: Scope) -> None:
        caught.append(exc)

    limit = RateLimit("5/minute", key=by_user, before_auth=True)
    client, auth = with_auth(index, limits=limit, after_exception=[remember])
    async with client:
        headers = {"Authorization": f"Bearer {auth.create_token('ann')}"}
        assert await statuses(client, "/", 1, headers=headers) == [500]
    assert "'user' is not defined in scope" in str(caught[0])


# --- both phases


async def test_a_response_describes_both_phases_and_keeps_its_own_headers() -> None:
    @get("/", sync_to_thread=False)
    def handler() -> Response[str]:
        return Response("ok", headers={"RateLimit": '"own";a=7', "X-Other": "kept"})

    limits = Limits(RateLimit("3/minute", before_auth=True), "2/minute")
    async with client_for(handler, limits=limits) as client:
        response = await client.get("/")
    assert response.headers["x-other"] == "kept"
    assert response.headers.get_list("ratelimit") == ['"own";a=7, "2/minute";a=1;w=60, "3/minute";a=2;w=60']
    assert response.headers.get_list("ratelimit-policy") == ['"2/minute";q=2;w=60, "3/minute";q=3;w=60']


async def test_a_late_refusal_has_used_the_early_quota() -> None:
    limits = Limits(RateLimit("3/minute", before_auth=True), "1/minute")
    async with client_for(index, limits=limits) as client:
        refused = [(await client.get("/")).headers["ratelimit"] for _ in range(4)][1:]
    assert refused == ['"1/minute";a=0;w=60', '"1/minute";a=0;w=60', '"3/minute";a=0;w=60']


# --- headers


async def test_headers_of_allowed_and_refused_responses() -> None:
    async with client_for(index, limits="1/minute") as client:
        allowed, refused = await client.get("/"), await client.get("/")
    assert allowed.headers["ratelimit-policy"] == refused.headers["ratelimit-policy"] == '"1/minute";q=1;w=60'
    assert allowed.headers["ratelimit"] == refused.headers["ratelimit"] == '"1/minute";a=0;w=60'
    assert "retry-after" not in allowed.headers
    assert refused.headers["retry-after"] == "60"
    assert refused.json() == {"status_code": 429, "detail": "Rate limit exceeded: 1/minute"}


async def test_headers_can_be_turned_off() -> None:
    async with client_for(index, limits="1/minute", options={"headers": False}) as client:
        allowed, refused = await client.get("/"), await client.get("/")
    assert (allowed.status_code, refused.status_code) == (200, 429)
    assert refused.headers["retry-after"] == "60"
    for response in (allowed, refused):
        assert not {"ratelimit", "ratelimit-policy"} & set(response.headers)


async def test_errors_of_the_handler_have_headers() -> None:
    @get("/", sync_to_thread=False)
    def handler() -> None:
        raise HTTPException(status_code=418)

    async with client_for(handler, limits="2/minute") as client:
        response = await client.get("/")
    assert (response.status_code, response.headers["ratelimit"]) == (418, '"2/minute";a=1;w=60')


async def test_redirects_count_but_have_no_headers() -> None:
    @get("/", sync_to_thread=False)
    def handler() -> Redirect:
        return Redirect("/elsewhere", status_code=307)

    async with client_for(handler, limits="1/minute") as client:
        response = await client.get("/", follow_redirects=False)
        assert response.status_code == 307
        assert not {"ratelimit", "ratelimit-policy"} & set(response.headers)
        assert await statuses(client, "/", 1, follow_redirects=False) == [429]


async def test_the_response_cache_does_not_keep_the_headers() -> None:
    @get("/", cache=True, sync_to_thread=False)
    def cached() -> str:
        return uuid.uuid4().hex

    async with client_for(cached, limits="3/minute", options={"key": by_header}) as client:
        first = await client.get("/", headers={"x-client": "a"})
        second = await client.get("/", headers={"x-client": "a"})
        third = await client.get("/", headers={"x-client": "b"})
    assert first.text == second.text == third.text
    assert [response.headers["ratelimit"] for response in (first, second, third)] == [
        '"3/minute";a=2;w=60',
        '"3/minute";a=1;w=60',
        '"3/minute";a=2;w=60',
    ]


# --- refusals


async def test_exception_handlers_of_the_user_are_used() -> None:
    def handle(source: str) -> Callable[[Request[Any, Any, Any], RateLimitExceededException], Response[Any]]:
        def handler(_: Request[Any, Any, Any], exc: RateLimitExceededException) -> Response[Any]:
            content = {"source": source, "refused": [decision.name for decision in exc.decisions]}
            return Response(content, status_code=503, headers=exc.headers, media_type=MediaType.JSON)

        return handler

    @get("/own", exception_handlers={RateLimitExceededException: handle("route")}, sync_to_thread=False)
    def own() -> str:
        return "ok"

    app: Any = {"exception_handlers": {RateLimitExceededException: handle("app")}}
    async with client_for(index, own, limits="1/minute;9/hour", **app) as client:
        for path, source in (("/", "app"), ("/own", "route")):
            assert (await client.get(path)).status_code == 200
            response = await client.get(path)
            assert response.status_code == 503
            assert response.json() == {"source": source, "refused": ["1/minute"]}
            assert response.headers["retry-after"] == "60"
            assert response.headers["ratelimit"] == '"1/minute";a=0;w=60, "9/hour";a=8;w=3600'


# --- requests that are left alone


async def test_options_requests_are_not_counted() -> None:
    @route("/explicit", http_method=[HttpMethod.GET, HttpMethod.OPTIONS], sync_to_thread=False)
    def explicit() -> str:
        return "ok"

    store = FrozenStore()
    async with client_for(index, explicit, limits="1/minute", options={"store": store}) as client:
        assert await statuses(client, "/", 3, method="OPTIONS") == [204] * 3
        assert await statuses(client, "/explicit", 3, method="OPTIONS") == [200] * 3
        assert store.calls == 0
        assert await statuses(client, "/explicit", 2) == [200, 429]


async def test_unmatched_routes_are_not_counted() -> None:
    store = FrozenStore()
    async with client_for(index, limits="1/minute", options={"store": store}) as client:
        assert await statuses(client, "/missing", 3) == [404] * 3
        assert await statuses(client, "/", 1, method="POST") == [405]
    assert store.calls == 0


async def test_head_requests_are_limited() -> None:
    @head("/", sync_to_thread=False)
    def handler() -> None: ...

    async with client_for(index, handler, limits="1/minute") as client:
        assert await statuses(client, "/", 2, method="HEAD") == [200, 429]
        assert await statuses(client, "/", 1) == [200]


async def test_websockets_and_mounted_apps_are_left_alone() -> None:
    @websocket_handler("/ws")
    async def socket(socket: WebSocket[Any, Any, Any]) -> None:
        await socket.accept()
        await socket.send_text("ok")
        await socket.close()

    @asgi("/mounted", is_mount=True, copy_scope=True)
    async def mounted(scope: Scope, receive: Receive, send: Send) -> None:
        await Response("ok").to_asgi_response(Request(scope))(scope, receive, send)

    limits = Limits(RateLimit("1/minute", before_auth=True), "1/hour")
    store = FrozenStore()
    async with client_for(socket, mounted, limits=limits, options={"store": store}) as client:
        for _ in range(2):
            async with await client.websocket_connect("/ws") as session:
                assert await session.receive_text() == "ok"
        assert await statuses(client, "/mounted/path", 3) == [200] * 3
    assert store.calls == 0


# --- stores


async def test_a_store_failure_allows_without_headers(caplog: pytest.LogCaptureFixture) -> None:
    async with client_for(index, limits="1/minute", options={"store": BrokenStore()}) as client:
        response = await client.get("/")
    assert response.status_code == 200
    assert "ratelimit" not in response.headers
    assert (logging.ERROR, "litestar_ratelimit") in [(r.levelno, r.name) for r in caplog.records]


async def test_a_store_failure_can_deny() -> None:
    options = {"store": BrokenStore(), "on_store_error": "deny"}
    async with client_for(index, limits="1/minute", options=options) as client:
        assert (await client.get("/")).status_code == 503


async def test_two_apps_share_limits_through_redis(redis_url: str) -> None:
    prefix = f"litestar-ratelimit-test:{uuid.uuid4()}"

    def client() -> AsyncTestClient[Litestar]:
        options = {"store": RedisStore.from_url(redis_url, timeout=10), "prefix": prefix}
        limits = Limits(RateLimit("4/hour", before_auth=True), RateLimit("3/hour", algorithm="moving-window"))
        return client_for(index, limits=limits, options=options)

    async with client() as one, client() as two:
        assert await statuses(one, "/", 2) == [200, 200]
        response = await two.get("/")
        assert response.headers["ratelimit-policy"] == '"3/hour";q=3;w=3600, "4/hour";q=4;w=3600'
        assert await statuses(two, "/", 1) == [429]
    async with Redis.from_url(redis_url) as redis:
        keys = [key async for key in redis.scan_iter(f"{prefix}:*")]
        assert len(keys) == 2
        await redis.delete(*keys)
