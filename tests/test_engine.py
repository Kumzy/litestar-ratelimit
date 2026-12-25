"""The engine and the injectable limiter on top of it."""

import hashlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import pytest
from litestar.exceptions import ImproperlyConfiguredException, ServiceUnavailableException
from typing_extensions import override

from litestar_ratelimit import Decision, MemoryStore, RateLimit, RateLimiter
from litestar_ratelimit._engine import Engine, Hit
from litestar_ratelimit._store import Check, Outcome, Store, StoreError


class RecordingStore(MemoryStore):
    """A working store that remembers what it was asked."""

    def __init__(self) -> None:
        super().__init__(_clock=lambda: 1.8e15)
        self.calls: list[list[Check]] = []

    @property
    def keys(self) -> list[str]:
        return [check.key for call in self.calls for check in call]

    @override
    async def apply(self, checks: Sequence[Check], *, consume: bool) -> list[Outcome]:
        self.calls.append(list(checks))
        return await super().apply(checks, consume=consume)


class FailingStore(Store):
    def __init__(self, error: Exception) -> None:
        self.error = error

    @override
    async def apply(self, checks: Sequence[Check], *, consume: bool) -> list[Outcome]:
        raise self.error

    @override
    async def reset(self, key: str) -> None:
        raise self.error

    @override
    async def close(self) -> None:
        pass


@pytest.fixture
def store() -> RecordingStore:
    return RecordingStore()


@pytest.fixture
def limiter(store: RecordingStore) -> RateLimiter:
    return RateLimiter(Engine(store))


def hit(rate: str, *, identity: str = "ann", cost: int = 1, **options: Any) -> Hit:
    return Hit(RateLimit(rate, **options), rate, "default", identity, cost)


def failing(**options: Any) -> Engine:
    return Engine(FailingStore(StoreError("down")), **options)


# --- several limits at once


async def test_several_hits_make_one_store_call(store: RecordingStore) -> None:
    decisions = await Engine(store).apply([hit("5/minute"), hit("9/day", cost=2)], consume=True)
    assert len(store.calls) == 1
    assert decisions is not None
    assert [(d.name, d.rate, d.allowed, d.remaining) for d in decisions] == [
        ("5/minute", "5/minute", True, 4),
        ("9/day", "9/day", True, 7),
    ]


async def test_a_refusal_consumes_nothing(store: RecordingStore) -> None:
    engine = Engine(store)
    decisions = await engine.apply([hit("5/minute"), hit("1/day", cost=2)], consume=True)
    assert decisions is not None
    assert [(d.allowed, d.remaining) for d in decisions] == [(True, 5), (False, 1)]


async def test_no_hits_make_no_store_call(store: RecordingStore) -> None:
    assert await Engine(store).apply([], consume=True) == []
    assert store.calls == []


async def test_the_resolved_rate_is_used_for_a_dynamic_limit(store: RecordingStore) -> None:
    limit = RateLimit(lambda _: "ignored", name="plan")
    decisions = await Engine(store).apply([Hit(limit, "3/hour", "default", "ann", 1)], consume=True)
    assert decisions is not None
    assert (decisions[0].name, decisions[0].rate, decisions[0].remaining) == ("plan", "3/hour", 2)


@pytest.mark.parametrize("rate", ["nope", "1/second;5/minute"])
async def test_an_invalid_dynamic_rate_raises(store: RecordingStore, rate: str) -> None:
    with pytest.raises(ValueError, match="rate"):
        await Engine(store).apply([Hit(RateLimit("1/day"), rate, "default", "ann", 1)], consume=True)


async def test_defaults_apply_unless_the_limit_says_otherwise(store: RecordingStore) -> None:
    engine = Engine(store, algorithm="fixed-window", prefix="app")
    await engine.apply([hit("5/minute"), hit("6/minute", algorithm="moving-window")], consume=True)
    await engine.apply([hit("7/minute", burst=3)], consume=True)
    checks = [check for call in store.calls for check in call]
    assert [(c.algorithm, c.amount, c.window, c.capacity) for c in checks] == [
        ("fixed-window", 5, 60, 5),
        ("moving-window", 6, 60, 6),
        ("gcra", 7, 60, 3),
    ]
    assert [key.rsplit(":", 1)[0] for key in store.keys] == ["app:fixed-window", "app:moving-window", "app:gcra"]


# --- the injectable limiter


async def test_hit_until_refused_then_reset(limiter: RateLimiter) -> None:
    first = await limiter.hit("2/minute", "ann")
    assert (first.allowed, first.remaining, first.retry_after) == (True, 1, None)
    assert first.replenish_after is not None
    await limiter.hit("2/minute", "ann")

    refused = await limiter.hit("2/minute", "ann")
    assert (refused.allowed, refused.remaining) == (False, 0)
    assert refused.retry_after is not None
    assert (await limiter.hit("2/minute", "bob")).allowed

    await limiter.reset("2/minute", "ann")
    assert (await limiter.peek("2/minute", "ann")).remaining == 2


async def test_peek_does_not_consume(limiter: RateLimiter) -> None:
    for _ in range(3):
        assert await limiter.peek("1/minute", "ann") == Decision(
            name="1/minute", rate="1/minute", allowed=True, remaining=1, replenish_after=None, retry_after=None
        )


async def test_cost(limiter: RateLimiter) -> None:
    assert (await limiter.hit("5/minute", "ann", cost=3)).remaining == 2
    assert not (await limiter.peek("5/minute", "ann", cost=3)).allowed
    assert (await limiter.hit("5/minute", "ann", cost=0)).remaining == 2
    impossible = await limiter.hit("5/minute", "ann", cost=6)
    assert (impossible.allowed, impossible.retry_after) == (False, None)


async def test_request_only_fields_of_the_limit_are_ignored(limiter: RateLimiter) -> None:
    limit = RateLimit("5/minute", key=lambda _: "other", cost=4, skip=lambda _: True)
    assert (await limiter.hit(limit, "ann")).remaining == 4


@pytest.mark.parametrize("limit", ["nope", "", "1/second;5/minute", RateLimit(lambda _: "1/day", name="plan")])
async def test_invalid_limits_raise(limiter: RateLimiter, limit: str | RateLimit) -> None:
    calls: list[Callable[..., Awaitable[object]]] = [limiter.hit, limiter.peek, limiter.reset]
    for call in calls:
        with pytest.raises(ValueError, match="rate"):
            await call(limit, "ann")


@pytest.mark.parametrize("cost", [-1, True, 0.5])
async def test_a_bad_cost_raises(limiter: RateLimiter, cost: Any) -> None:
    for call in (limiter.hit, limiter.peek):
        with pytest.raises(ValueError, match="cost of '5/minute'"):
            await call("5/minute", "ann", cost=cost)


async def test_disabled_always_allows_without_the_store() -> None:
    limiter = RateLimiter(failing(enabled=False, on_store_error="deny"))
    full = Decision(name="1/day", rate="1/day", allowed=True, remaining=1, replenish_after=None, retry_after=None)
    assert await limiter.hit("1/day", "ann", cost=2) == full
    assert await limiter.peek("1/day", "ann") == full
    await limiter.reset("1/day", "ann")


# --- store failures


async def test_a_store_failure_is_allowed_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    limiter = RateLimiter(failing())
    limit = RateLimit("5/minute", burst=3)
    for call in (limiter.hit, limiter.peek):
        decision = await call(limit, "secret-identity")
        assert (decision.allowed, decision.remaining) == (True, 3)
        assert (decision.replenish_after, decision.retry_after) == (None, None)
    await limiter.reset(limit, "secret-identity")

    assert [(r.name, r.levelno) for r in caplog.records] == [("litestar_ratelimit", logging.ERROR)] * 3
    assert "down" in caplog.text
    assert "secret-identity" not in caplog.text


async def test_the_engine_signals_an_allowed_failure() -> None:
    assert await failing().apply([hit("5/minute")], consume=True) is None


@pytest.mark.parametrize(
    ("default", "own"), [("deny", None), ("allow", "deny")], ids=["plugin-wide", "limit overrides plugin"]
)
async def test_a_store_failure_is_denied(default: Any, own: Any) -> None:
    limiter = RateLimiter(failing(on_store_error=default))
    limit = RateLimit("5/minute", on_store_error=own)
    calls: list[Callable[..., Awaitable[object]]] = [limiter.hit, limiter.peek, limiter.reset]
    for call in calls:
        with pytest.raises(ServiceUnavailableException):
            await call(limit, "ann")


async def test_a_limit_can_allow_when_the_plugin_denies() -> None:
    limiter = RateLimiter(failing(on_store_error="deny"))
    assert (await limiter.hit(RateLimit("5/minute", on_store_error="allow"), "ann")).allowed


async def test_one_denying_limit_denies_the_call() -> None:
    with pytest.raises(ServiceUnavailableException):
        await failing().apply([hit("5/minute"), hit("9/day", on_store_error="deny")], consume=True)


async def test_other_errors_are_not_store_failures() -> None:
    limiter = RateLimiter(Engine(FailingStore(RuntimeError("bug"))))
    with pytest.raises(RuntimeError, match="bug"):
        await limiter.hit("5/minute", "ann")


@pytest.mark.parametrize("options", [{"algorithm": "token-bucket"}, {"on_store_error": "Deny"}])
def test_invalid_defaults_fail_at_startup(store: RecordingStore, options: dict[str, Any]) -> None:
    with pytest.raises(ImproperlyConfiguredException):
        Engine(store, **options)


# --- which hits share a counter


async def test_equal_limits_share_a_counter_with_the_engine(store: RecordingStore) -> None:
    engine = Engine(store)
    limit = RateLimit("5 per 1 minute", name="Login", scope="auth")
    await engine.apply([Hit(limit, "5 per 1 minute", "auth", "ann", 1)], consume=True)
    same = RateLimit("5/minute", name="login", scope="auth", algorithm="sliding-window")
    assert (await RateLimiter(engine).hit(same, "ann")).remaining == 3


async def test_no_scope_is_the_default_scope(limiter: RateLimiter) -> None:
    await limiter.hit("5/minute", "ann")
    assert (await limiter.peek(RateLimit("5/minute", scope="default"), "ann")).remaining == 4


async def test_any_difference_gives_another_counter(limiter: RateLimiter, store: RecordingStore) -> None:
    base = {"name": "n", "scope": "s"}
    limits = [
        RateLimit("5/minute", **base),
        RateLimit("6/minute", **base),
        RateLimit("5/hour", **base),
        RateLimit("5/minute", name="other", scope="s"),
        RateLimit("5/minute", name="n", scope="other"),
        RateLimit("5/minute", algorithm="gcra", **base),
        RateLimit("5/minute", burst=9, **base),
        RateLimit("5/minute", algorithm="fixed-window", **base),
    ]
    for limit in limits:
        await limiter.hit(limit, "ann")
    await limiter.hit(limits[0], "bob")
    assert len(set(store.keys)) == len(limits) + 1


async def test_concatenation_does_not_collide(limiter: RateLimiter, store: RecordingStore) -> None:
    await limiter.hit(RateLimit("5/minute", name="n", scope="a"), "bc")
    await limiter.hit(RateLimit("5/minute", name="n", scope="ab"), "c")
    await limiter.hit(RateLimit("5/minute", name="a", scope="s"), "bc")
    await limiter.hit(RateLimit("5/minute", name="ab", scope="s"), "c")
    assert len(set(store.keys)) == 4


# --- stored keys


async def test_the_identity_is_not_in_the_key(limiter: RateLimiter, store: RecordingStore) -> None:
    await limiter.hit("5/minute", "my-api-key")
    assert "my-api-key" not in store.keys[0]
    assert store.keys[0].startswith("ratelimit:sliding-window:")


async def test_any_string_is_an_identity(limiter: RateLimiter, store: RecordingStore) -> None:
    for identity in ("", "é", "\0", "\ud800", "\udfff", "x" * 10_000):
        await limiter.hit("5/minute", identity)
    assert len(set(store.keys)) == 6
    assert len({len(key) for key in store.keys}) == 1


async def test_a_secret_changes_the_key() -> None:
    long = b"x" * 65
    keys: list[str] = []
    for secret in (None, "a" * 16, b"b" * 16, b"x" * 64, long, long + b"y"):
        store = RecordingStore()
        await RateLimiter(Engine(store, secret=secret)).hit("5/minute", "ann")
        keys += store.keys
    assert len(set(keys)) == 6
    assert hashlib.blake2b(long).hexdigest() not in "".join(keys)


async def test_a_secret_may_be_str_or_bytes() -> None:
    stores = RecordingStore(), RecordingStore()
    await RateLimiter(Engine(stores[0], secret="é" * 8)).hit("5/minute", "ann")
    await RateLimiter(Engine(stores[1], secret=("é" * 8).encode())).hit("5/minute", "ann")
    assert stores[0].keys == stores[1].keys


@pytest.mark.parametrize("secret", ["", "short", b"x" * 15, 12345678901234567890])
def test_a_bad_secret_fails_at_startup_without_being_shown(store: RecordingStore, secret: Any) -> None:
    with pytest.raises(ImproperlyConfiguredException, match="secret must be") as caught:
        Engine(store, secret=secret)
    assert not secret or str(secret) not in str(caught.value)
