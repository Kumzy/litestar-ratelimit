from dataclasses import dataclass

from litestar import Litestar, post
from litestar.di import TypeDependency
from litestar.exceptions import NotAuthorizedException, TooManyRequestsException
from litestar.params import JSONBody

from litestar_ratelimit import RateLimit, RateLimiter, RateLimitPlugin

FAILED_LOGINS = RateLimit("5 per 15 minutes", scope="failed-login", algorithm="moving-window")


@dataclass
class Login:
    email: str
    password: str


@post("/login")
async def login(data: JSONBody[Login], limiter: TypeDependency[RateLimiter]) -> str:
    account = data.email.lower()
    if not (await limiter.peek(FAILED_LOGINS, account)).allowed:
        raise TooManyRequestsException
    if data.password != "correct":  # check it properly in a real app
        await limiter.hit(FAILED_LOGINS, account)
        raise NotAuthorizedException
    await limiter.reset(FAILED_LOGINS, account)
    return "welcome"


app = Litestar(route_handlers=[login], plugins=[RateLimitPlugin()])
