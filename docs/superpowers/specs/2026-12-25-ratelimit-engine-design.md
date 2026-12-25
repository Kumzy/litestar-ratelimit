# litestar-ratelimit: design

Date: 2026-12-25. Status: approved. Plan: `docs/superpowers/plans/2026-12-25-v3-engine.md`.

Items marked **(call)** are decisions made by the author, not requested by the project owner.

## Intent

Litestar ships one fixed-window, app-wide limiter whose lock is local to a process. This package is a
serious replacement: several window algorithms, limits on every layer, and storage that is correct across
workers. Flask-Limiter is the model for features. It targets Litestar v3 only and is meant for general use.

## Goals

- Four algorithms: fixed window, moving window, sliding window counter (default), GCRA.
- Limits on app, router, controller and handler, merged by name as Litestar merges `dependencies` and `opt`.
- One Redis call per request (two if a route has limits both before and after authentication); within a call, all
  limits are checked before any is consumed.
- Refused requests consume nothing, and `Retry-After` is accurate.
- Typed public API, a small codebase, clear public and private modules, strong tests.

## Non-goals (first version)

Litestar v2, WebSockets, ASGI mounts, Memcached, MongoDB, Redis Cluster, meta limits, a CLI, memory fallback,
`on_breach` (use Litestar exception handlers), `deduct_when` (use the injected limiter), legacy
`X-RateLimit-*` headers, trusting `X-Forwarded-For` (use the server's proxy support), a documentation site and CI. `docs/roadmap.md` keeps the deferred features.

## Anti-goals

- Extension points nobody asked for: no strategy registry, no public algorithm classes.
- Memory and Redis behaving differently.
- Silent misconfiguration: invalid static limits fail at startup.

## Constraints

- v3 is not on PyPI. Development pins `litestar` to git commit `547cb2c` through `tool.uv.sources`; package
  metadata declares `litestar>=3.0.0b0`. The package cannot be released before v3 is.
- `ConfigurablePlugin` and `PluginConfig` landed in v3 on 2026-12-23 and may change. Only `limits.py` and
  `plugin.py` may import them.
- Python 3.11+, uv, ruff, pyrefly strict, pytest, `make check`: unchanged.

## Approaches

| | Gains | Costs |
|---|---|---|
| **A. Own engine (chosen)** | One Redis call, all-or-nothing limits, exact `Retry-After`, GCRA | We maintain the Redis script; fewer backends |
| B. The `limits` library | Least code, more backends | 2-3 calls, no GCRA, refused fixed-window hits consume, limits consumed one by one |

The owner approved A, the v3-only target, and the feature scope above. This replaces the PRD's "engine =
`limits`" and "`opt`-based layers" decisions. `.agents/tech-stack.md` and the PRD are updated first.

## Public API

```python
app = Litestar(
    route_handlers=[...],
    plugins=[RateLimitPlugin(store=RedisStore(redis))],  # MemoryStore() by default
    plugin_configs=[Limits("50/hour;200/day")],
)

@post("/login", plugin_configs=[Limits("5/minute")])                    # added to outer limits
@get("/bulk", plugin_configs=[Limits(RateLimit("500/hour", name="50/hour"))])  # same name: closest wins
@get("/search", plugin_configs=[Limits("1/second", replace=True)])      # drops outer limits
@get("/ping", plugin_configs=[Limits.exempt()])

Limits(
    RateLimit("1000/day", key=by_user),                              # own key function
    RateLimit(rate_for_plan, name="plan", key=by_user),              # dynamic rate
    RateLimit("100/hour", scope="reports", cost=5),                  # shared by routes, weighted
    RateLimit("100/minute", algorithm="gcra", burst=10),
    RateLimit("300/minute", before_auth=True),                       # also counts failed authentication
)
```

### `Limits(*limits: str | RateLimit, replace: bool = False)`

- A frozen `PluginConfig`. Strings may hold several rates separated by `;` or `,`, each becoming a `RateLimit`.
- `merge(outer)` combines by name, compared case-insensitively. The closest layer wins for the same name, in the
  outer limit's position; other names are kept, outer first. With `replace=True`, outer limits are dropped.
- An unnamed limit is named after its rate, so `Limits("5/minute")` on a route adds to outer limits. Reuse a name
  to loosen a limit.
- `Limits.exempt()` is an empty, replacing `Limits`; a closer layer may add limits again. `Limits()` is an error.
- Two `Limits` on one layer merge like two layers. Duplicate names inside one `Limits` raise `ImproperlyConfiguredException`.

### `RateLimit(rate, *, name, key, scope, cost, algorithm, burst, skip, before_auth, on_store_error)`

| Field | Meaning | Default |
|---|---|---|
| `rate` | One rate string, or a callable returning one, or `None` for "no limit on this request" | required |
| `name` | Header policy name and part of the storage key | the rate string, or the callable's `__name__` |
| `key` | Callable giving the client identity | plugin's `key` |
| `scope` | Shares the counter between routes using the same scope, name, rate and algorithm | method + path template |
| `cost` | Integer or callable | `1` |
| `algorithm` | `"fixed-window"`, `"moving-window"`, `"sliding-window"`, `"gcra"` | plugin's `algorithm` |
| `burst` | Capacity, GCRA only; selects GCRA when no `algorithm` is given | the rate's amount |
| `skip` | Callable; true means this limit does not apply | none |
| `before_auth` | Enforce before app-level authentication | `False` |
| `on_store_error` | `"allow"` or `"deny"` | plugin's `on_store_error` |

- Rate grammar, as in Flask-Limiter: `<count> (/ | per) [<n>] <second|minute|hour|day|week>[s]`, for example
  `10/2 minutes`. Months and years are left out because their length varies; use `30 days`. **(call)**
- Callables take the `Request` and may be sync or async. Sync ones run on the event loop, so must not block.
- A static cost above capacity fails at startup. A dynamic one is refused without `Retry-After`. Cost `0` is
  never refused and consumes nothing, it only reports state; use `peek` as a gate. A negative cost raises `ValueError`.
- An invalid dynamic rate raises rather than silently using another limit. **(call)**

### `RateLimitPlugin(...)`

| Argument | Default |
|---|---|
| `store` | `MemoryStore()` |
| `key` | client IP; requests with no client address share the identity `"unknown"` |
| `algorithm` | `"sliding-window"` |
| `skip` | none; true exempts the whole request, e.g. static files or internal traffic |
| `headers` | `True`; `False` keeps only `Retry-After` on a 429 |
| `on_store_error` | `"allow"`: log and let through. `"deny"`: respond 503 |
| `prefix` | `"ratelimit"` |
| `secret` | none; `str` or `bytes`, 16 bytes or more. Keys the identity hash so known emails or IPs cannot be guessed from stored keys |
| `enabled` | `True`; when `False` nothing is limited, and the injected limiter always allows |

The plugin registers `RateLimiter` for injection by type and closes the store on shutdown.

**Order relative to authentication.** The plugin installs the middleware twice: first in the app's list for limits with
`before_auth=True`, last for the others. Each does nothing when the route has no limit for it. Early limits count requests that
fail authentication but cannot use `request.user`; reading it raises. Late limits can, but never see a 401. A request refused by a late limit has already used its early
quota. The plugin should be listed last, after `litestar-security`'s `SecurityPlugin` in particular (it appends its middleware), so other plugins cannot change this order. Security attached to a router or controller
always runs after both.

### `RateLimiter` (injected)

```python
FAILED = RateLimit("5/15 minutes", scope="failed-login")

@post("/login")
async def login(data: JSONBody[Login], limiter: TypeDependency[RateLimiter]) -> Token:
    if not (await limiter.peek(FAILED, data.email)).allowed:
        raise TooManyRequestsException
    ...  # on a wrong password:
    await limiter.hit(FAILED, data.email)
```

- `hit(limit, key, *, cost=1) -> Decision`, `peek(limit, key, *, cost=1) -> Decision`, `reset(limit, key)`.
- `limit` is a rate string or static `RateLimit`. Its `key`, `cost` and `skip` fields are ignored; a callable rate
  raises `ValueError`. With no `scope`, `"default"` is used.
- With the same scope, name, rate, algorithm and identity it addresses the same counter as the middleware.
- `Decision` is frozen: `name`, `rate` (the resolved rate string), `allowed`, `remaining`, `replenish_after` and
  `retry_after`, both in seconds as floats. `replenish_after` is the time until `remaining` next rises, `None` at full
  quota. `retry_after` is `None` when allowed or when the request can never pass.
- Store failures follow `on_store_error` (if any limit in the call says `"deny"`, it is denied): an allowing decision, or `ServiceUnavailableException`. `reset` logs under
  `"allow"`.

### Errors and stores

- `RateLimitExceededException(TooManyRequestsException)` has `.decisions`, the refused ones.
- `MemoryStore()`, and `RedisStore(client, *, timeout=1.0)` with `RedisStore.from_url(url)`. A passed client stays the
  caller's to close; one made by `from_url` is closed by the store.
- Custom stores are not supported yet **(call)**. Both stores share a private interface, `apply(checks, *, consume)`,
  `reset(key)` and `close()`, and a private error for backend failures and timeouts. It can be made public later.

## Request flow

1. Bypass if disabled, not HTTP, `OPTIONS`, exempt, or `skip` is true. Unmatched routes never reach the middleware.
2. For each limit, evaluate `skip`, rate, identity and cost, then build a `Check`. Errors in user callables propagate;
   they are never treated as store failures.
3. Call `store.apply(checks, consume=True)` once per phase that has limits.
4. If any limit refuses, consume nothing and raise. `Retry-After` is the largest among refused limits, rounded up,
   and absent if any can never pass.
5. Otherwise call the app and add headers when the response starts. When both phases have limits, their headers are
   combined; a 429 need only describe the phase that refused.

Storage key: `{prefix}:{algorithm}:{digest}`. The digest (BLAKE2b) covers scope, name, rate, burst and identity with unambiguous
separators, keyed with the plugin's `secret` when set, so raw identities such as API keys are never stored and values cannot collide by concatenation. Changing
a rate starts a new counter. Handlers with several paths count each path separately unless given a `scope`.

## Algorithms

Time is in microseconds. `n` is the amount, `w` the window, `c` the cost.

- **Fixed window:** a count and a start, the window starting at the first request. Retry when it ends.
- **Moving window:** a log of timestamps within the last `w`; an entry leaves exactly `w` after it was made. Retry
  when enough old entries have expired for `c`.
- **Sliding window counter:** two counters on windows aligned to the clock; estimate
  `previous * (1 - elapsed / w) + current`. Retry is solved from this formula, including the case where the current
  window must first become the previous one.
- **GCRA:** a time and a backlog, equivalent to one theoretical arrival time but without its rounding drift; interval `w / n`,
  capacity `burst`.

`remaining` is the floor of what is left, never negative. `replenish_after` is the retry time for a cost of
`remaining + 1`, so one solver per algorithm serves both and `retry_after` is never shorter than it.

**Numbers:** both stores use double-precision floats and the same order of operations, and Redis saves them without loss
(`%.17g`), so results match exactly. Retry times are rounded up so that a request made at that moment always passes; being up to
1 ms late is acceptable (waiting 2 ms less than `retry_after` must fail).

If any check refuses, other decisions report their state without consumption.

**Memory:** private pure functions over a dict. No `await` happens during `apply`, so it is atomic on one event loop.
Expired entries are swept at most once a minute. State is per process, which the README states plainly.

**Redis:** one Lua script implements all four, reads Redis `TIME`, evaluates every check, then writes only if all pass.
Every key gets an expiry. At most 50 calls run at once per store, so a burst cannot exhaust connections and fail open. Standalone and Sentinel are supported; Cluster is not, because one script's keys must share a slot.

## Headers

IETF draft-12 field names, with one entry per limit; formatting lives in one private module because the draft may change:

```
RateLimit-Policy: "50/hour";q=50;w=3600, "200/day";q=200;w=86400
RateLimit: "50/hour";a=49;w=3600, "200/day";a=199;w=86400
```

The example is the first request under fixed window. In `RateLimit`, `w` is `replenish_after` rounded up: the period in which
the client can use no more than `a`, as the draft defines it. It is omitted at full quota.

For GCRA, `q` is the rate's amount. Names must be printable ASCII, checked at startup. `RateLimit*` fields are omitted on
3xx responses. When the store failed, no `RateLimit*` headers are sent.

## Code structure

```
src/litestar_ratelimit/
  __init__.py      public exports
  plugin.py        RateLimitPlugin
  limits.py        Limits, RateLimit, Algorithm
  limiter.py       RateLimiter, Decision
  stores.py        MemoryStore, RedisStore (redis imported lazily)
  exceptions.py    RateLimitExceededException
  _middleware.py  _headers.py  _algorithms.py  _rate.py  _keys.py  _store.py  _engine.py
  _redis.lua
```

Everything public is exported from `__init__`; private modules may change at any time. The exact placement of shared
types is the builder's choice if import cycles require it. Runtime dependencies: `litestar` and `typing-extensions` (for `override` on Python 3.11). Extra: `redis`.
`limits`, `aiomcache`, `fakeredis` and the memcached extra are removed.

## Existing code

The MVP modules are replaced. Tests for behaviour that still holds are carried over (per-layer overrides, custom keys, exemption,
429 responses). The package has never been released, so there is no compatibility layer. The two bugs found in it become
regression tests: only the first of several limits enforced, and routes with equal limits sharing a counter.

## Testing

- Algorithms: exact values with a controlled clock, including boundaries, cost, retry and reset. Waiting `retry_after`
  must succeed; 2 ms less must fail.
- Store contract: the same suite against memory and a real Redis, plus seeded random sequences compared step by step.
  The Redis store accepts a private clock override for this.
- Redis concurrency: many parallel hits never exceed the limit.
- Integration through `AsyncTestClient`: layers, limits before and after auth, sharing, dynamic limits, `OPTIONS`, headers, auth-based keys, injection,
  store failure in both modes, shutdown.
- Redis tests start a local `redis-server` or use `REDIS_URL`; they skip with a visible reason if neither exists.
- Coverage gate raised from 80% to 95%, with branches. **(call)**

## Left to the builder

Internal names, Lua layout, sweep details, and task order. The README gains an adapter example for `litestar-security`'s `RateLimiter` port, only if that package runs on v3 (otherwise it goes to the
roadmap), a quick start, an algorithm guide, Redis
setup, key functions, proxies, and the failed-login recipe.
