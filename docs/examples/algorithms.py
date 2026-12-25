from litestar import Litestar, get, post

from litestar_ratelimit import Limits, RateLimit, RateLimitPlugin


@post("/login", plugin_configs=[Limits(RateLimit("5 per 15 minutes", algorithm="moving-window"))])
async def login() -> None: ...


# burst selects GCRA: 10 requests at once, then one every 0.6 seconds
@get("/search", plugin_configs=[Limits(RateLimit("100/minute", burst=10))])
async def search() -> None: ...


app = Litestar(
    route_handlers=[login, search],
    plugins=[RateLimitPlugin(algorithm="fixed-window")],
    plugin_configs=[Limits("5000/day")],
)
