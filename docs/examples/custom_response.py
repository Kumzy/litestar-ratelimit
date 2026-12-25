from typing import Any

from litestar import Litestar, Request, Response, get

from litestar_ratelimit import Limits, RateLimitExceededException, RateLimitPlugin


def too_many_requests(_: Request[Any, Any, Any], exc: RateLimitExceededException) -> Response[dict[str, object]]:
    return Response(
        {"error": "slow down", "limits": [decision.name for decision in exc.decisions]},
        status_code=exc.status_code,
        headers=exc.headers,  # keeps Retry-After
    )


@get("/")
async def index() -> str:
    return "hello"


app = Litestar(
    route_handlers=[index],
    plugins=[RateLimitPlugin()],
    plugin_configs=[Limits("2/minute")],
    exception_handlers={RateLimitExceededException: too_many_requests},
)
