from typing import Any

from litestar import Litestar, Request, get

from litestar_ratelimit import Limits, RateLimit, RateLimitPlugin


def report_cost(request: Request[Any, Any, Any]) -> int:
    return 10 if request.query_params.get("format") == "pdf" else 1


reports = Limits(RateLimit("100/hour", scope="reports", cost=report_cost))


@get("/reports/sales", plugin_configs=[reports])
async def sales() -> str:
    return "sales"


@get("/reports/stock", plugin_configs=[reports])
async def stock() -> str:
    return "stock"


app = Litestar(route_handlers=[sales, stock], plugins=[RateLimitPlugin()])
