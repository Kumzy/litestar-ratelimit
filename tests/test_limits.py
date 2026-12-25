import dataclasses
from collections.abc import Callable
from functools import partial, reduce
from typing import Any

import pytest
from litestar import Request
from litestar.exceptions import ImproperlyConfiguredException
from litestar.plugins.base import PluginConfig

from litestar_ratelimit import Limits, RateLimit


def plan_rate(_: Request[Any, Any, Any]) -> str:
    return "5/minute"


def merged(*layers: Limits) -> Limits:
    """Fold layers outermost first, as Litestar does."""
    return reduce(lambda outer, inner: inner.merge(outer), layers)


def summary(limits: Limits) -> list[tuple[str, object]]:
    return [(limit.name, limit.rate) for limit in limits.limits]


def test_rate_limit_defaults() -> None:
    limit = RateLimit("10/minute")
    assert (limit.rate, limit.name, limit.cost, limit.before_auth) == ("10/minute", "10/minute", 1, False)
    assert (limit.key, limit.scope, limit.algorithm, limit.burst, limit.skip, limit.on_store_error) == (None,) * 6


def test_default_name_is_the_stripped_rate_as_written() -> None:
    assert RateLimit("  10 Per Minute ").name == "10 Per Minute"


def test_explicit_name_wins() -> None:
    assert RateLimit("10/minute", name="login").name == "login"


def test_dynamic_rate_is_named_after_the_callable() -> None:
    assert RateLimit(plan_rate).name == "plan_rate"


def test_callable_without_a_name_needs_one() -> None:
    rate = partial(plan_rate)
    with pytest.raises(ImproperlyConfiguredException, match="name"):
        RateLimit(rate)
    assert RateLimit(rate, name="plan").name == "plan"


def test_rate_limit_is_frozen_and_takes_options_by_keyword() -> None:
    limit = RateLimit("10/minute")
    with pytest.raises(dataclasses.FrozenInstanceError):
        limit.name = "other"  # pyrefly: ignore
    with pytest.raises(TypeError):
        RateLimit("10/minute", "login")  # pyrefly: ignore


@pytest.mark.parametrize(
    "build",
    [
        lambda: RateLimit("ten per minute"),
        lambda: RateLimit("0/minute"),
        lambda: RateLimit("5/second;100/day"),
        lambda: RateLimit("10/minute", name="limité"),
        lambda: RateLimit("10/minute", name="a\nb"),
        lambda: RateLimit("10/minute", algorithm="token-bucket"),  # pyrefly: ignore
        lambda: RateLimit("10/minute", on_store_error="ignore"),  # pyrefly: ignore
        lambda: RateLimit("10/minute", cost=-1),
        lambda: RateLimit(plan_rate, cost=-1),
        lambda: RateLimit("10/minute", cost=11),
        lambda: RateLimit("10/minute", algorithm="gcra", burst=3, cost=4),
        lambda: RateLimit(plan_rate, algorithm="gcra", burst=3, cost=4),
        lambda: RateLimit("10/minute", algorithm="gcra", burst=0),
        lambda: RateLimit("10/minute", algorithm="fixed-window", burst=20),
        lambda: RateLimit("10/minute", algorithm="sliding-window", burst=20),
        lambda: RateLimit("10/minute", algorithm="moving-window", burst=20),
        lambda: RateLimit("10/minute", burst=True),
        lambda: RateLimit("10/minute", burst=2.5),  # pyrefly: ignore
        lambda: RateLimit("10/minute", burst="20"),  # pyrefly: ignore
        lambda: RateLimit("10/minute", burst=1_000_000_001),
        lambda: RateLimit("10/minute", cost=True),
        lambda: RateLimit("10/minute", cost=1.5),  # pyrefly: ignore
        lambda: RateLimit("10/minute", cost="1"),  # pyrefly: ignore
        lambda: RateLimit("10/minute", cost=None),  # pyrefly: ignore
        lambda: RateLimit(plan_rate, cost=1_000_000_001),
        lambda: RateLimit("1000000001/minute"),
        lambda: RateLimit("1/367 days"),
    ],
)
def test_invalid_rate_limit_fails_on_creation(build: Callable[[], RateLimit]) -> None:
    with pytest.raises(ImproperlyConfiguredException):
        build()


@pytest.mark.parametrize(
    "build",
    [
        lambda: RateLimit("10/minute", cost=0),
        lambda: RateLimit("10/minute", cost=10),
        lambda: RateLimit("10/minute", algorithm="gcra", burst=20, cost=15),
        lambda: RateLimit("10/minute", burst=1_000_000_000),
        lambda: RateLimit(plan_rate, cost=1000),
        lambda: RateLimit("10/minute", cost=lambda _: 1000),
    ],
)
def test_valid_rate_limit(build: Callable[[], RateLimit]) -> None:
    assert build().name


def test_burst_implies_gcra() -> None:
    assert RateLimit("10/minute", burst=20).algorithm == "gcra"


def test_strings_become_one_limit_per_rate() -> None:
    limits = Limits("5/second; 100/day", "1000/week")
    assert summary(limits) == [("5/second", "5/second"), ("100/day", "100/day"), ("1000/week", "1000/week")]
    assert limits.replace is False


def test_limits_is_a_frozen_plugin_config() -> None:
    limits = Limits("5/second")
    assert isinstance(limits, PluginConfig)
    assert limits == Limits(RateLimit("5/second"))
    with pytest.raises(dataclasses.FrozenInstanceError):
        limits.replace = True  # pyrefly: ignore


@pytest.mark.parametrize(
    "build",
    [
        Limits,
        lambda: Limits(""),
        lambda: Limits("5/second;"),
        lambda: Limits("nope"),
        lambda: Limits("5/minute;5/minute"),
        lambda: Limits("5/minute", "5/MINUTE"),
        lambda: Limits(RateLimit("1/day", name="Login"), RateLimit("2/day", name="login")),
        lambda: Limits(RateLimit("1/day", name="straße".upper()), RateLimit("2/day", name="strasse")),
    ],
)
def test_invalid_limits_fail_on_creation(build: Callable[[], Limits]) -> None:
    with pytest.raises(ImproperlyConfiguredException):
        build()


def test_merge_across_four_layers() -> None:
    app = Limits(RateLimit("100/minute", name="default"), "5000/day")
    router = Limits("50/hour")
    controller = Limits(RateLimit("10/second", name="burst"))
    handler = Limits(RateLimit("1000/minute", name="default"), "5/minute")

    assert summary(merged(app, router, controller, handler)) == [
        ("default", "1000/minute"),
        ("5000/day", "5000/day"),
        ("50/hour", "50/hour"),
        ("burst", "10/second"),
        ("5/minute", "5/minute"),
    ]


def test_same_name_in_any_case_is_won_by_the_closest_layer() -> None:
    result = merged(
        Limits(RateLimit("1/minute", name="Default"), "9/day"),
        Limits(RateLimit("2/minute", name="DEFAULT")),
        Limits(RateLimit("3/minute", name="default")),
    )
    assert summary(result) == [("default", "3/minute"), ("9/day", "9/day")]


def test_replace_drops_outer_limits() -> None:
    result = merged(Limits("1/day"), Limits("2/day"), Limits("3/day", replace=True), Limits("4/day"))
    assert summary(result) == [("3/day", "3/day"), ("4/day", "4/day")]


def test_exempt_removes_everything() -> None:
    assert merged(Limits("1/day"), Limits.exempt()).limits == ()


def test_a_closer_layer_can_limit_again_after_exempt() -> None:
    assert summary(merged(Limits("1/day"), Limits.exempt(), Limits("2/day"))) == [("2/day", "2/day")]


@pytest.mark.parametrize("middle", [Limits("2/day", replace=True), Limits.exempt()])
def test_merging_keeps_replace_whatever_the_grouping(middle: Limits) -> None:
    outer, inner = Limits("1/day"), Limits("3/day")
    assert inner.merge(middle).merge(outer) == inner.merge(middle.merge(outer))


def test_merge_leaves_both_sides_unchanged() -> None:
    outer, inner = Limits("1/day"), Limits("2/day")
    inner.merge(outer)
    assert (summary(outer), summary(inner)) == ([("1/day", "1/day")], [("2/day", "2/day")])


def test_lambda_rate_needs_a_name() -> None:
    with pytest.raises(ImproperlyConfiguredException, match="name is required"):
        RateLimit(lambda _: "1/minute")
    assert RateLimit(lambda _: "1/minute", name="plan").name == "plan"
