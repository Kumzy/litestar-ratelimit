"""Unit tests for the :class:`RateLimit` value object."""

import limits
import pytest

from litestar_ratelimit.limits import RateLimit


def test_parses_single_limit() -> None:
    rl = RateLimit("100/minute")
    assert isinstance(rl.items, tuple)
    assert len(rl.items) == 1
    assert rl.amount == 100
    assert rl.window_seconds == 60
    assert rl.name == "100/minute"


def test_primary_item_is_first_parsed_item() -> None:
    rl = RateLimit("100/minute")
    assert isinstance(rl.item, limits.RateLimitItem)
    assert rl.item is rl.items[0]


def test_parses_multiple_limits() -> None:
    rl = RateLimit("10/second;1000/hour")
    assert len(rl.items) == 2
    # Convenience accessors describe the first (primary) declared limit.
    assert rl.amount == 10
    assert rl.window_seconds == 1
    assert [item.amount for item in rl.items] == [10, 1000]
    assert [item.get_expiry() for item in rl.items] == [1, 3600]


def test_strips_surrounding_whitespace() -> None:
    assert RateLimit(" 100/minute ") == RateLimit("100/minute")
    assert RateLimit(" 100/minute ").name == "100/minute"


def test_accepts_per_syntax() -> None:
    rl = RateLimit("100 per minute")
    assert rl.amount == 100
    assert rl.window_seconds == 60
    # Equality is by spec string: the user's spelling is preserved verbatim.
    assert rl != RateLimit("100/minute")


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "abc", "100/", "/minute", "100 per fortnight", "10/second;;"],
)
def test_invalid_spec_raises_value_error(bad: str) -> None:
    with pytest.raises(ValueError, match="invalid rate limit spec"):
        RateLimit(bad)


def test_is_hashable_and_equal_by_spec() -> None:
    first = RateLimit("100/minute")
    second = RateLimit("100/minute")
    assert first == second
    assert hash(first) == hash(second)
    assert {first, second} == {first}


def test_distinct_specs_are_not_equal() -> None:
    assert RateLimit("100/minute") != RateLimit("100/hour")


def test_repr_includes_spec() -> None:
    assert "100/minute" in repr(RateLimit("100/minute"))
