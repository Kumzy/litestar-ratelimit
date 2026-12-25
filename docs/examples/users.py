from dataclasses import dataclass
from typing import Any

from litestar import Litestar, Request, get
from litestar.connection import ASGIConnection
from litestar.security.jwt import JWTAuth, Token

from litestar_ratelimit import Limits, RateLimit, RateLimitPlugin


@dataclass
class User:
    id: str
    rate: str = "100/minute"
    is_admin: bool = False


async def load_user(token: Token, _: ASGIConnection[Any, Any, Any, Any]) -> User:
    return User(id=token.sub, is_admin=token.sub == "admin")


def by_user(request: Request[User, Token, Any]) -> str:
    return request.user.id


def plan_rate(request: Request[User, Token, Any]) -> str | None:
    return None if request.user.is_admin else request.user.rate


@get("/")
async def index() -> str:
    return "hello"


auth = JWTAuth[User, Token](retrieve_user_handler=load_user, token_secret="change-me-to-a-long-random-secret")

app = Litestar(
    route_handlers=[index],
    on_app_init=[auth.on_app_init],
    plugins=[RateLimitPlugin()],
    plugin_configs=[
        Limits(
            RateLimit("300/minute", before_auth=True),  # per IP, and counts failed authentication
            RateLimit(plan_rate, key=by_user),  # a different rate for each user
        )
    ],
)
