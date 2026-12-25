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
