from litestar import Litestar, get

from litestar_ratelimit import Limits, RateLimitPlugin, RedisStore


@get("/")
async def index() -> str:
    return "hello"


app = Litestar(
    route_handlers=[index],
    plugins=[
        RateLimitPlugin(
            store=RedisStore.from_url("redis://localhost:6379/0", timeout=0.5),
            on_store_error="deny",
            prefix="shop",
            secret="change-me-to-a-long-random-value",
        )
    ],
    plugin_configs=[Limits("100/minute")],
)
