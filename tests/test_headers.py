import pytest

from litestar_ratelimit import Decision
from litestar_ratelimit._headers import rate_limit_headers, retry_after


def decision(
    rate: str = "5/minute",
    *,
    name: str | None = None,
    remaining: int = 4,
    replenish_after: float | None = 60.0,
    retry: float | None = None,
) -> Decision:
    return Decision(
        name=name or rate,
        rate=rate,
        allowed=True,
        remaining=remaining,
        replenish_after=replenish_after,
        retry_after=retry,
    )


def test_one_limit() -> None:
    assert rate_limit_headers([decision()]) == {
        "RateLimit-Policy": '"5/minute";q=5;w=60',
        "RateLimit": '"5/minute";a=4;w=60',
    }


def test_several_limits_keep_their_order() -> None:
    decisions = [
        decision("50/hour", remaining=49, replenish_after=3600.0),
        decision("200 per 2 days", name="daily", remaining=199, replenish_after=172_800.0),
    ]
    assert rate_limit_headers(decisions) == {
        "RateLimit-Policy": '"50/hour";q=50;w=3600, "daily";q=200;w=172800',
        "RateLimit": '"50/hour";a=49;w=3600, "daily";a=199;w=172800',
    }


def test_no_limits_give_no_headers() -> None:
    assert rate_limit_headers([]) == {}


def test_no_effective_window_at_full_quota() -> None:
    headers = rate_limit_headers([decision(remaining=5, replenish_after=None)])
    assert headers["RateLimit"] == '"5/minute";a=5'
    assert headers["RateLimit-Policy"] == '"5/minute";q=5;w=60'


@pytest.mark.parametrize(("seconds", "window"), [(0.001, 1), (1.0, 1), (1.001, 2), (59.5, 60)])
def test_effective_window_is_rounded_up(seconds: float, window: int) -> None:
    assert rate_limit_headers([decision(replenish_after=seconds)])["RateLimit"] == f'"5/minute";a=4;w={window}'


def test_names_are_quoted() -> None:
    headers = rate_limit_headers([decision(name='a "b" \\ c, d;e')])
    assert headers["RateLimit"] == '"a \\"b\\" \\\\ c, d;e";a=4;w=60'
    assert headers["RateLimit-Policy"] == '"a \\"b\\" \\\\ c, d;e";q=5;w=60'


@pytest.mark.parametrize(
    ("waits", "expected"),
    [([2.0], "2"), ([2.001], "3"), ([0.001], "1"), ([0.0], "1"), ([1.5, 30.2, 7.0], "31")],
)
def test_retry_after_is_the_longest_wait_rounded_up(waits: list[float], expected: str) -> None:
    assert retry_after([decision(retry=wait) for wait in waits]) == expected


@pytest.mark.parametrize("waits", [[None], [2.0, None], [None, 2.0]])
def test_no_retry_after_when_a_limit_can_never_pass(waits: list[float | None]) -> None:
    assert retry_after([decision(retry=wait) for wait in waits]) is None
