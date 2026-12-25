from dataclasses import replace

from litestar import get
from litestar.exceptions import TooManyRequestsException
from litestar.testing import create_test_client

from litestar_ratelimit import Decision, RateLimitExceededException

REFUSED = Decision(name="login", rate="5/minute", allowed=False, remaining=0, replenish_after=2.0, retry_after=2.0)


def test_the_refused_decisions_are_kept() -> None:
    error = RateLimitExceededException([REFUSED])
    assert isinstance(error, TooManyRequestsException)
    assert error.decisions == (REFUSED,)
    assert error.headers == {"Retry-After": "2"}


def test_no_retry_after_when_a_limit_can_never_pass() -> None:
    never = replace(REFUSED, retry_after=None)
    assert RateLimitExceededException([REFUSED, never], headers={"X-Other": "1"}).headers == {"X-Other": "1"}


def test_the_response() -> None:
    @get("/", sync_to_thread=False)
    def handler() -> None:
        raise RateLimitExceededException([REFUSED])

    with create_test_client(handler) as client:
        response = client.get("/")
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "2"
    assert response.json() == {"status_code": 429, "detail": "Rate limit exceeded: 5/minute"}
