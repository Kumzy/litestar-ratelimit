from litestar import Litestar, get

from litestar_ratelimit import Limits, RateLimit, RateLimitPlugin


# three windows, with the default algorithm
@get("/search", plugin_configs=[Limits("2/second;30/minute;500/day")])
async def search() -> None: ...


# a different algorithm for each window
@get(
    "/export",
    plugin_configs=[
        Limits(
            RateLimit("3/minute", algorithm="moving-window"),
            RateLimit("5/day", algorithm="fixed-window"),
        )
    ],
)
async def export() -> None: ...


app = Litestar(route_handlers=[search, export], plugins=[RateLimitPlugin()])
