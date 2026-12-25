from litestar import Litestar, get

from litestar_ratelimit import Limits, RateLimit, RateLimitPlugin


# 1000/minute replaces the app's "default", and 5000/day still applies
@get("/bulk", plugin_configs=[Limits(RateLimit("1000/minute", name="default"))])
async def bulk() -> None: ...


# only 10/second applies
@get("/search", plugin_configs=[Limits("10/second", replace=True)])
async def search() -> None: ...


# no limit
@get("/health", plugin_configs=[Limits.exempt()])
async def health() -> None: ...


app = Litestar(
    route_handlers=[bulk, search, health],
    plugins=[RateLimitPlugin()],
    plugin_configs=[Limits(RateLimit("100/minute", name="default"), "5000/day")],
)
