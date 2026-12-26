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
pip install "litestar-ratelimit @ git+https://github.com/Kumzy/litestar-ratelimit"
```

This is the Litestar commit the package is tested with. The package is not on PyPI yet: install it from its repository, never
by its name alone.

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

## Documentation

**<https://kumzy.github.io/litestar-ratelimit/>**: how layers merge, choosing an algorithm, limits per user, Redis, recipes and the API reference.

Three things to know before going to production:

- **Use Redis as soon as you have more than one worker.** The default store counts separately in each process.
- **Behind a proxy**, configure your server to trust it, or all clients share the proxy's IP.
- **The default algorithm is an estimate.** For strict limits such as logins, use `algorithm="moving-window"`.

## Development

```bash
make install   # set up the environment
make check     # lint, types and tests
make coverage  # tests with the coverage gate
make docs      # build the documentation in docs/_build/html
```

The Redis tests use `REDIS_URL` if set, or start a local `redis-server`. They are skipped if there is neither.
