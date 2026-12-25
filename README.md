# litestar-ratelimit

Rate limiting for [Litestar](https://litestar.dev) 3: four algorithms, limits on every layer, and storage in memory or Redis.

- **Several limits at once.** All are checked before any is consumed, so a refused request uses no quota (limits before and after
  authentication are checked separately).
- **Limits on the app, routers, controllers and handlers**, merged by name as Litestar merges `dependencies`.
- **Correct across workers.** With Redis, each check is one atomic script and one round trip.
- **Before or after authentication**, chosen per limit.
- **Standard headers**: `RateLimit`, `RateLimit-Policy` and an accurate `Retry-After`.
- **Fully typed**, with no dependency besides Litestar and `typing-extensions`.

> Litestar 3 has not been released yet. Until it is, this package only works with Litestar's `main` branch.

## Install

```
pip install "litestar @ git+https://github.com/litestar-org/litestar@547cb2c57eb6419c6f35c7d030b414bc649c3268"
pip install litestar-ratelimit  # once published; until then, install it from its repository
```

This is the Litestar commit the package is tested with.

## Quick start

```python
from litestar import Litestar, get, post
from litestar_ratelimit import Limits, RateLimitPlugin


@get("/")
async def index() -> str:
    return "50 per hour and 200 per day, from the app"


@post("/contact", plugin_configs=[Limits("5/minute")])
async def contact() -> str:
    return "5 per minute, as well as the limits of the app"


@get("/health", plugin_configs=[Limits.exempt()])
async def health() -> str:
    return "no limit"


app = Litestar(
    route_handlers=[index, contact, health],
    plugins=[RateLimitPlugin()],
    plugin_configs=[Limits("50/hour;200/day")],
)
```

By default, each limit counts per client IP and per route. Each method and path of a handler counts on its own; give the limit a
`scope` to count them together. When the only limit of a route is `5/minute`, a request over it gets:

```
HTTP/1.1 429 Too Many Requests
Retry-After: 42
RateLimit-Policy: "5/minute";q=5;w=60
RateLimit: "5/minute";a=0;w=42
```

A rate is `<count>/<unit>` or `<count> per <n> <unit>s`, with units from `second` to `week`: `10/second`, `100 per 5 minutes`,
`1000/30 days`.

## How layers merge

Limits are merged by name, from the app to the handler. The closest layer wins for the same name, and other names are kept.
A limit without a name is named after its rate.

```python
from litestar import Litestar, get
from litestar_ratelimit import Limits, RateLimit, RateLimitPlugin


# 1000/minute replaces the app's "default"; 5000/day still applies
@get("/bulk", plugin_configs=[Limits(RateLimit("1000/minute", name="default"))])
async def bulk() -> None: ...


# only 10/second applies
@get("/search", plugin_configs=[Limits("10/second", replace=True)])
async def search() -> None: ...


app = Litestar(
    route_handlers=[bulk, search],
    plugins=[RateLimitPlugin()],
    plugin_configs=[Limits(RateLimit("100/minute", name="default"), "5000/day")],
)
```

So adding `Limits("1000/minute")` to a route does **not** loosen a stricter limit of the app. Reuse its name, or `replace=True`.

App-level limits also apply to the OpenAPI pages and static files. Exempt those with the plugin's `skip`.

## Choosing an algorithm

| Algorithm | Good for | Trade-off |
|---|---|---|
| `"sliding-window"` (default) | Most APIs | An estimate: if a client sends all its requests at the end of one window, up to almost twice the limit can fit in the time of one window. For small limits, `Retry-After` can exceed the window |
| `"moving-window"` | Strict, small limits such as login attempts | Exact, but stores one entry per request; avoid it for limits in the tens of thousands |
| `"fixed-window"` | Simple quotas | Cheapest; allows twice the limit around the end of a window |
| `"gcra"` | Smooth traffic with controlled bursts | A steady rate plus up to `burst` requests at once |

Set it for all limits with `RateLimitPlugin(algorithm=...)`, or for one:

```python
from litestar_ratelimit import RateLimit

login = RateLimit("5 per 15 minutes", algorithm="moving-window")
api = RateLimit("100/minute", burst=10)  # burst selects GCRA
```

## Limits per user, plan, or cost

```python
from typing import Any

from litestar import Request
from litestar_ratelimit import Limits, RateLimit


def by_user(request: Request[Any, Any, Any]) -> str:
    return str(request.user.id)


def plan_rate(request: Request[Any, Any, Any]) -> str | None:
    return None if request.user.is_admin else request.user.rate  # None: no limit


limits = Limits(
    RateLimit("300/minute", before_auth=True),  # per IP, and counts failed authentication
    RateLimit(plan_rate, key=by_user),  # a different rate for each user
    RateLimit("100/hour", scope="reports", cost=5),  # one counter for every route with this scope
)
```

`key`, `rate`, `cost` and `skip` take the request and can be sync or async. Sync functions run on the event loop, so they must not block.

### Before or after authentication

- **After (default):** `request.user` is available, but requests that fail authentication never reach the limit.
- **`before_auth=True`:** every request that reaches a route counts, except `OPTIONS`, but `request.user` is not available, and using it gives a `500`.
  The plugin's own `key` and `skip` also run at that point: if they use `request.user`, give the limit its own, such as `key=remote_address`.

This concerns authentication set up on the app. **List `RateLimitPlugin` last**, after any plugin that adds authentication. Litestar's
JWT authentication skips `HEAD` requests by default, and any path you exclude, such as `/login`. There, a limit that uses `request.user` gives a `500`: use `Limits(..., replace=True)`, or a `skip`.
A route with limits of both kinds makes two calls to the store.

## Redis

```
pip install "litestar-ratelimit[redis]"
```

```python
from litestar_ratelimit import RateLimitPlugin, RedisStore

plugin = RateLimitPlugin(
    store=RedisStore.from_url("redis://localhost:6379/0", timeout=0.5),
    on_store_error="deny",
    secret="change-me-to-a-long-random-value",
)
```

- **Use Redis as soon as you have more than one worker.** `MemoryStore`, the default, counts separately in each process.
- **If Redis fails or is too slow**, `on_store_error="allow"` (default) lets requests through and `"deny"` responds `503`. Both log an error. It can
  also be set on one `RateLimit`.
- **Your own client:** `RedisStore(client)` leaves closing it to you. The store uses up to 50 connections at once, so a shared pool needs that
  many on top of your own use.
- **Identities are hashed** before being stored. Without `secret`, someone who can read Redis could still check whether a given IP or email is in it.
- **Several apps on one Redis database** need different prefixes, `RateLimitPlugin(prefix="shop")`, or they may share counters.
- Redis Cluster is not supported.

## Using the limiter in your code

Ask for a `RateLimiter` to count something else than requests, such as failed logins only:

```python
from dataclasses import dataclass

from litestar import Litestar, post
from litestar.di import TypeDependency
from litestar.exceptions import NotAuthorizedException, TooManyRequestsException
from litestar.params import JSONBody
from litestar_ratelimit import RateLimit, RateLimiter, RateLimitPlugin

FAILED_LOGINS = RateLimit("5 per 15 minutes", scope="failed-login", algorithm="moving-window")


@dataclass
class Login:
    email: str
    password: str


@post("/login")
async def login(data: JSONBody[Login], limiter: TypeDependency[RateLimiter]) -> str:
    account = data.email.lower()
    if not (await limiter.peek(FAILED_LOGINS, account)).allowed:
        raise TooManyRequestsException
    if data.password != "correct":  # check it properly in a real app
        await limiter.hit(FAILED_LOGINS, account)
        raise NotAuthorizedException
    await limiter.reset(FAILED_LOGINS, account)
    return "welcome"


app = Litestar(route_handlers=[login], plugins=[RateLimitPlugin()])
```

- **Without a `scope`, every use of the same rate shares one counter**, unlike limits on routes. Give each purpose its own scope.
- The `key`, `cost` and `skip` of a `RateLimit` are ignored here: pass the identity and the cost to `hit`.

Attempts sent at the same moment can all pass `peek` before any is counted. For a hard cap, call `hit` first and `reset` on success.

## Good to know

- **Behind a proxy**, the client IP is the proxy's until your server is told to trust it, for example with uvicorn's `--proxy-headers` and
  `--forwarded-allow-ips`. `X-Forwarded-For` is never read here, because clients can forge it. Clients without an address, as with a Unix
  socket, all share one counter.
- **Custom 429 responses:** handle `RateLimitExceededException`, whose `decisions` tell which limits refused. Pass `exc.headers` on to
  keep `Retry-After`.
- **Headers** follow [draft 12](https://datatracker.ietf.org/doc/draft-ietf-httpapi-ratelimit-headers/) of the IETF standard. Turn them off with `headers=False`.
- `OPTIONS` requests, WebSockets and ASGI handlers, mounted or not, are not limited, even if they declare `Limits`.
- Create one plugin per app: when an app shuts down, it closes the plugin's store.
- The plugin needs the first and last places among the app's middleware, so it cannot be combined with other middleware that
  requires them through `MiddlewareConstraints`.
- `RateLimitPlugin(enabled=False)` turns everything off, for example in tests.

Planned features, and why they are not here yet: [roadmap](docs/roadmap.md).

## Development

```bash
make install   # set up the environment
make check     # lint, types and tests
make coverage  # tests with the coverage gate
```

The Redis tests use `REDIS_URL` if set, or start a local `redis-server`. They are skipped if there is neither.
