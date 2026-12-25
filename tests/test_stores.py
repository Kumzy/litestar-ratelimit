"""Behaviour every store must have. The ``store`` fixture runs all of it against each backend."""

import random
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, replace

import pytest
from redis.asyncio import Redis
from typing_extensions import override

from litestar_ratelimit._store import Check, Outcome, Store
from litestar_ratelimit.limits import Algorithm
from litestar_ratelimit.stores import MemoryStore, RedisStore

ALGORITHMS: tuple[Algorithm, ...] = ("fixed-window", "moving-window", "sliding-window", "gcra")
SECOND = 1_000_000


@dataclass
class Clock:
    """A clock in whole microseconds, starting at a realistic time that is also the start of an hour."""

    now: int = 1_800_000_000 * SECOND

    def __call__(self) -> float:
        return float(self.now)

    def advance(self, seconds: float) -> None:
        self.now += round(seconds * SECOND)


@pytest.fixture
def clock() -> Clock:
    return Clock()


class PrefixedRedisStore(RedisStore):
    """Keeps the keys of each test apart, as the server is shared."""

    prefix = ""

    @override
    async def apply(self, checks: Sequence[Check], *, consume: bool) -> list[Outcome]:
        return await super().apply([replace(check, key=self.prefix + check.key) for check in checks], consume=consume)

    @override
    async def reset(self, key: str) -> None:
        await super().reset(self.prefix + key)


@pytest.fixture
async def redis_store(clock: Clock, redis_url: str) -> AsyncIterator[Store]:
    async with Redis.from_url(redis_url) as client:
        store = PrefixedRedisStore(client, timeout=10, _clock=clock)
        store.prefix = f"litestar-ratelimit-test:{uuid.uuid4()}:"
        yield store
        await store.close()
        async for key in client.scan_iter(f"{store.prefix}*"):
            await client.delete(key)


@pytest.fixture(params=["memory", "redis"])
def store(request: pytest.FixtureRequest, clock: Clock) -> Store:
    if request.param == "memory":
        return MemoryStore(_clock=clock)
    redis_store: Store = request.getfixturevalue("redis_store")
    return redis_store


def make(  # noqa: PLR0913
    algorithm: Algorithm, amount: int, window: int, *, cost: int = 1, capacity: int | None = None, key: str = "key"
) -> Check:
    return Check(key, algorithm, amount, window, amount if capacity is None else capacity, cost)


async def hit(store: Store, check: Check) -> Outcome:
    (outcome,) = await store.apply([check], consume=True)
    return outcome


async def peek(store: Store, check: Check) -> Outcome:
    (outcome,) = await store.apply([check], consume=False)
    return outcome


async def test_fixed_window(store: Store, clock: Clock) -> None:
    check = make("fixed-window", 3, 60)
    clock.advance(10)  # the window starts at the first hit, not on the minute
    assert await hit(store, check) == Outcome(allowed=True, remaining=2, replenish_after=60.0, retry_after=None)
    clock.advance(20)
    assert await hit(store, replace(check, cost=2)) == Outcome(
        allowed=True, remaining=0, replenish_after=40.0, retry_after=None
    )
    clock.advance(39.999999)
    assert await hit(store, check) == Outcome(allowed=False, remaining=0, replenish_after=0.001, retry_after=0.001)
    clock.advance(0.000001)
    assert await peek(store, check) == Outcome(allowed=True, remaining=3, replenish_after=None, retry_after=None)
    assert await hit(store, check) == Outcome(allowed=True, remaining=2, replenish_after=60.0, retry_after=None)


async def test_moving_window(store: Store, clock: Clock) -> None:
    check = make("moving-window", 4, 60)
    assert await hit(store, check) == Outcome(allowed=True, remaining=3, replenish_after=60.0, retry_after=None)
    clock.advance(10)
    await hit(store, replace(check, cost=2))
    clock.advance(20)
    assert await hit(store, check) == Outcome(allowed=True, remaining=0, replenish_after=30.0, retry_after=None)
    # one hit leaves after 30 s, the next two after 40 s and the last after 60 s
    for cost, retry_after in ((1, 30.0), (2, 40.0), (3, 40.0), (4, 60.0)):
        assert (await peek(store, replace(check, cost=cost))).retry_after == retry_after
    clock.advance(29.999999)
    assert (await hit(store, check)).allowed is False
    clock.advance(0.000001)
    assert await hit(store, check) == Outcome(allowed=True, remaining=0, replenish_after=10.0, retry_after=None)


async def test_sliding_window(store: Store, clock: Clock) -> None:
    check = make("sliding-window", 10, 60)
    clock.advance(30)
    # these 8 hits only start to fade when the next window begins, and the first is back 60/8 s later
    assert await hit(store, replace(check, cost=8)) == Outcome(
        allowed=True, remaining=2, replenish_after=37.5, retry_after=None
    )
    # 5 fit once 3 of the 8 have faded: 30 s + 60 * 3/8
    assert await hit(store, replace(check, cost=5)) == Outcome(
        allowed=False, remaining=2, replenish_after=37.5, retry_after=52.5
    )
    clock.advance(45)  # 15 s into the next window: 8 * 0.75 = 6 are left
    assert await hit(store, replace(check, cost=2)) == Outcome(
        allowed=True, remaining=2, replenish_after=7.5, retry_after=None
    )
    # 6 fit when 8 * (1 - e/60) + 2 = 4, so at e = 45
    assert (await peek(store, replace(check, cost=6))).retry_after == 30.0
    # the full quota needs both windows to be over
    assert (await peek(store, replace(check, cost=10))).retry_after == 105.0
    clock.advance(105)
    assert await peek(store, check) == Outcome(allowed=True, remaining=10, replenish_after=None, retry_after=None)


async def test_gcra(store: Store, clock: Clock) -> None:
    check = make("gcra", 6, 60, capacity=3)
    assert await hit(store, check) == Outcome(allowed=True, remaining=2, replenish_after=10.0, retry_after=None)
    assert await hit(store, replace(check, cost=2)) == Outcome(
        allowed=True, remaining=0, replenish_after=10.0, retry_after=None
    )
    clock.advance(4)
    assert await hit(store, replace(check, cost=2)) == Outcome(
        allowed=False, remaining=0, replenish_after=6.0, retry_after=16.0
    )
    clock.advance(16)
    assert await hit(store, check) == Outcome(allowed=True, remaining=1, replenish_after=10.0, retry_after=None)
    clock.advance(20)
    assert await peek(store, check) == Outcome(allowed=True, remaining=3, replenish_after=None, retry_after=None)


@pytest.mark.parametrize(("amount", "window", "interval"), [(7, 1, 0.143), (3, 60, 20.0), (7, 60, 8.572)])
async def test_gcra_burst_with_an_uneven_interval(
    store: Store, clock: Clock, amount: int, window: int, interval: float
) -> None:
    clock.advance(0.123457)
    check = make("gcra", amount, window)
    assert [(await hit(store, check)).remaining for _ in range(amount)] == list(reversed(range(amount)))
    assert await hit(store, check) == Outcome(
        allowed=False, remaining=0, replenish_after=interval, retry_after=interval
    )
    clock.advance(window)
    assert (await peek(store, check)).remaining == amount


async def test_gcra_keeps_its_rate_when_the_interval_is_not_a_whole_microsecond(store: Store, clock: Clock) -> None:
    # An arrival time stored as a double would move by 33.25 us per hit instead of 33.33
    check = make("gcra", 30_000, 1, capacity=30)
    await hit(store, replace(check, cost=30))
    for _ in range(2000):
        clock.advance(0.0001)
        assert (await hit(store, replace(check, cost=3))).remaining == 0


async def test_gcra_refills_on_time_when_products_exceed_a_double(store: Store, clock: Clock) -> None:
    # The interval is exactly 8192 us, but the arithmetic involves odd numbers above 2**53, so it is inexact
    amount, window, interval = 10_546_875, 86_400, 8192
    rng = random.Random(1)  # noqa: S311
    for index in range(200):
        check = make("gcra", amount, window, key=str(index))
        full_at = clock.now + window * SECOND
        await hit(store, replace(check, cost=amount))
        clock.now += rng.randrange(SECOND, window * SECOND // 2)
        await hit(store, check)
        full_at += interval

        cost = rng.randint(amount * 3 // 4, amount)
        fits_at = full_at - (amount - cost) * interval
        clock.now = fits_at - 1
        assert (await peek(store, check)).remaining == cost - 1
        clock.now = fits_at
        assert (await peek(store, check)).remaining == cost


@pytest.mark.parametrize("algorithm", ALGORITHMS)
async def test_peek_consumes_nothing(store: Store, algorithm: Algorithm) -> None:
    check = make(algorithm, 5, 60, cost=5)
    for _ in range(2):
        assert await peek(store, check) == Outcome(allowed=True, remaining=5, replenish_after=None, retry_after=None)


@pytest.mark.parametrize("algorithm", ALGORITHMS)
async def test_zero_cost_is_always_allowed_and_changes_nothing(
    store: Store, clock: Clock, algorithm: Algorithm
) -> None:
    free = make(algorithm, 5, 60, cost=0)
    assert await hit(store, free) == Outcome(allowed=True, remaining=5, replenish_after=None, retry_after=None)
    clock.advance(10)
    used_up = await hit(store, replace(free, cost=5))
    assert used_up.remaining == 0
    for _ in range(2):
        assert await hit(store, free) == used_up


@pytest.mark.parametrize("algorithm", ALGORITHMS)
async def test_cost_above_capacity_can_never_pass(store: Store, algorithm: Algorithm) -> None:
    outcome = await hit(store, make(algorithm, 5, 60, cost=6))
    assert outcome == Outcome(allowed=False, remaining=5, replenish_after=None, retry_after=None)


@pytest.mark.parametrize("algorithm", ALGORITHMS)
async def test_one_refusal_consumes_nothing_anywhere(store: Store, algorithm: Algorithm) -> None:
    others = [make(other, 5, 60, key=other) for other in ALGORITHMS]
    full = make(algorithm, 1, 60, key="full")
    await hit(store, full)

    refused = await store.apply([*others, full], consume=True)
    assert [outcome.allowed for outcome in refused] == [True, True, True, True, False]
    assert refused[-1].retry_after
    assert [outcome.remaining for outcome in refused] == [5, 5, 5, 5, 0]
    assert [outcome.remaining for outcome in await store.apply(others, consume=False)] == [5, 5, 5, 5]

    allowed = await store.apply(others, consume=True)
    assert [outcome.remaining for outcome in allowed] == [4, 4, 4, 4]


async def test_no_checks(store: Store) -> None:
    assert await store.apply([], consume=True) == []


@pytest.mark.parametrize("algorithm", ALGORITHMS)
async def test_reset_affects_one_key(store: Store, algorithm: Algorithm) -> None:
    first, second = make(algorithm, 5, 60, key="first"), make(algorithm, 5, 60, key="second")
    await store.apply([first, second], consume=True)
    await store.reset("first")
    await store.reset("unknown")
    assert [outcome.remaining for outcome in await store.apply([first, second], consume=False)] == [5, 4]


@pytest.mark.parametrize("algorithm", ALGORITHMS)
async def test_a_clock_moving_back_grants_no_quota(store: Store, clock: Clock, algorithm: Algorithm) -> None:
    check = make(algorithm, 5, 60)
    await hit(store, replace(check, cost=5))
    clock.advance(60)
    await hit(store, check)
    before = (await peek(store, check)).remaining
    clock.advance(-90)
    assert 0 <= (await peek(store, check)).remaining <= before


async def test_moving_window_stays_in_order_when_the_clock_moves_back(store: Store, clock: Clock) -> None:
    check = make("moving-window", 2, 60)
    start = clock.now
    allowed: list[bool] = []
    for seconds in (100, 50, 111, 111):
        clock.now = start + seconds * SECOND
        allowed.append((await hit(store, check)).allowed)
    assert allowed == [True, True, False, False]
    # the hit made at 50 counts as made at 100
    clock.now = start + 160 * SECOND - 1
    assert (await peek(store, check)).remaining == 0
    clock.now += 1
    assert (await peek(store, check)).remaining == 2


@pytest.mark.parametrize("algorithm", ALGORITHMS)
async def test_a_clock_moving_back_then_forward_grants_no_quota(
    store: Store, clock: Clock, algorithm: Algorithm
) -> None:
    check = make(algorithm, 5, 60)
    clock.advance(100)
    allowed = (await hit(store, check)).allowed
    clock.advance(-50)
    for _ in range(3):
        allowed += (await hit(store, check)).allowed
    clock.advance(61)
    # 11 s after the first hit, GCRA has not refilled a whole one and the windows are not over
    for _ in range(6):
        allowed += (await hit(store, check)).allowed
    assert allowed == 5


# (amount, window, capacity for GCRA). The large ones make products that a double cannot hold exactly.
RATES = [(1, 1, 3), (7, 1, 7), (3, 60, 2), (100, 3600, 250), (1_000_003, 86_400, 1_000_003), (9_999_991, 2_592_000, 77)]


@pytest.mark.parametrize(
    ("algorithm", "rate"),
    # a moving window stores every hit, so the large rates would only be slow
    [(algorithm, rate) for algorithm in ALGORITHMS for rate in RATES if algorithm != "moving-window" or rate[0] < 1000],
    ids=str,
)
async def test_random_traffic(store: Store, clock: Clock, algorithm: Algorithm, rate: tuple[int, int, int]) -> None:
    amount, window, burst = rate
    capacity = burst if algorithm == "gcra" else amount
    check = make(algorithm, amount, window, capacity=capacity)
    fill_time = window * capacity / amount
    rng = random.Random(f"{algorithm}{rate}")  # noqa: S311
    refusals = 0

    for _ in range(500):
        clock.advance(rng.choice([0, 0, 0.000001, rng.random() * fill_time / 10, rng.random() * fill_time * 2]))
        cost = rng.choice([1, 1, rng.randint(1, capacity), max(1, capacity // 3)])
        before = (await peek(store, check)).remaining
        outcome = await hit(store, replace(check, cost=cost))
        assert outcome.allowed is (cost <= before)
        assert outcome.remaining == before - cost * outcome.allowed

        if outcome.replenish_after is None:
            assert outcome.remaining == capacity
        elif rng.random() < 0.3:
            assert await _changes_after(
                store, clock, replace(check, cost=outcome.remaining + 1), outcome.replenish_after
            )
        if not outcome.allowed:
            refusals += 1
            retry_after = (await peek(store, replace(check, cost=cost))).retry_after
            if retry_after is not None:
                assert await _changes_after(store, clock, replace(check, cost=cost), retry_after)

    assert refusals > 10


async def _changes_after(store: Store, clock: Clock, check: Check, seconds: float) -> bool:
    """Whether ``check`` is refused 2 ms before ``seconds`` have passed and allowed right after. Moves the clock."""
    assert round(seconds, 3) == seconds > 0
    early = max(0, seconds - 0.002)
    clock.advance(early)
    refused = not (await peek(store, check)).allowed
    clock.advance(seconds - early)
    return refused and (await peek(store, check)).allowed


def _random_hits(seed: str, amount: int, window: int) -> list[tuple[int, int]]:
    """Return (microseconds since the last hit, cost) pairs that keep a limit busy."""
    rng = random.Random(seed)  # noqa: S311
    interval = window * SECOND // amount
    return [
        (rng.choice([0, 0, 1, interval, rng.randrange(interval * 4)]), rng.choice([1, 1, 1, rng.randint(1, amount)]))
        for _ in range(500)
    ]


REFERENCE_RATES = [(7, 1), (3, 60), (20, 60)]


@pytest.mark.parametrize(("amount", "window"), REFERENCE_RATES)
async def test_fixed_window_against_reference(store: Store, clock: Clock, amount: int, window: int) -> None:
    check = make("fixed-window", amount, window)
    start, used = -window * SECOND, 0
    for elapsed, cost in _random_hits("fixed", amount, window):
        clock.now += elapsed
        if (await hit(store, replace(check, cost=cost))).allowed:
            if clock.now >= start + window * SECOND:
                start, used = clock.now, 0
            used += cost
        assert used <= amount
        if clock.now < start + window * SECOND:
            assert (await peek(store, check)).remaining == amount - used


@pytest.mark.parametrize(("amount", "window"), REFERENCE_RATES)
async def test_moving_window_against_reference(store: Store, clock: Clock, amount: int, window: int) -> None:
    check = make("moving-window", amount, window)
    log: list[int] = []
    for elapsed, cost in _random_hits("moving", amount, window):
        clock.now += elapsed
        used = sum(entry > clock.now - window * SECOND for entry in log)
        outcome = await hit(store, replace(check, cost=cost))
        assert outcome.allowed is (used + cost <= amount)
        if outcome.allowed:
            log += [clock.now] * cost
            used += cost
        assert outcome.remaining == amount - used


@pytest.mark.parametrize(("amount", "window"), REFERENCE_RATES)
async def test_sliding_window_against_reference(store: Store, clock: Clock, amount: int, window: int) -> None:
    check = make("sliding-window", amount, window)
    width = window * SECOND
    counts: dict[int, int] = {}
    for elapsed, cost in _random_hits("sliding", amount, window):
        clock.now += elapsed
        index, into = divmod(clock.now, width)
        # rounded up in integers, so exactly
        used = counts.get(index, 0) - (-counts.get(index - 1, 0) * (width - into) // width)
        outcome = await hit(store, replace(check, cost=cost))
        assert outcome.allowed is (used + cost <= amount)
        if outcome.allowed:
            counts[index] = counts.get(index, 0) + cost
            used += cost
        assert outcome.remaining == amount - used


@pytest.mark.parametrize("burst", [1, 5, 30])
@pytest.mark.parametrize(("amount", "window"), REFERENCE_RATES)
async def test_gcra_never_exceeds_burst_plus_elapsed(
    store: Store, clock: Clock, amount: int, window: int, burst: int
) -> None:
    check = make("gcra", amount, window, capacity=burst)
    hits: list[tuple[int, int]] = []
    for elapsed, cost in _random_hits("gcra", amount, window):
        clock.now += elapsed
        if not (await hit(store, replace(check, cost=cost))).allowed:
            continue
        hits.append((clock.now, cost))
        total = 0
        for time, spent in reversed(hits):
            total += spent
            # total <= burst + elapsed / interval, in integers
            assert (total - burst) * window * SECOND <= (clock.now - time) * amount
    assert len(hits) > 50


@pytest.mark.parametrize("seed", range(20))
async def test_redis_store_answers_like_the_memory_store(redis_store: Store, clock: Clock, seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311
    memory = MemoryStore(_clock=clock)
    # what it has swept would not come back when the clock moves back
    memory._next_sweep = float("inf")  # noqa: SLF001
    limits = [
        make(algorithm, amount, window, capacity=burst if algorithm == "gcra" else amount, key=f"{algorithm}{amount}")
        for algorithm in ALGORITHMS
        for amount, window, burst in RATES
        if algorithm != "moving-window" or amount < 1000
    ]
    allowed = refused = 0
    for _ in range(300):
        clock.advance(
            rng.choice([0, 0.000001, rng.random(), rng.random() * 60, rng.random() * -90, rng.random() * 100_000])
        )
        checks = [
            replace(limit, cost=rng.choice([0, 1, 1, rng.randint(1, limit.capacity), limit.capacity + 1]))
            for limit in rng.sample(limits, rng.randint(1, 4))
        ]
        consume = rng.random() < 0.8
        outcomes = await redis_store.apply(checks, consume=consume)
        assert outcomes == await memory.apply(checks, consume=consume)
        allowed += consume and all(outcome.allowed for outcome in outcomes)
        refused += not all(outcome.allowed for outcome in outcomes)
        if rng.random() < 0.05:
            key = rng.choice(limits).key
            await redis_store.reset(key)
            await memory.reset(key)
    assert allowed > 50
    assert refused > 50


async def test_memory_store_sweeps_expired_entries_at_most_once_a_minute(clock: Clock) -> None:
    store = MemoryStore(_clock=clock)
    checks = [make(algorithm, 5, 10, key=algorithm) for algorithm in ALGORITHMS]
    lasting = make("fixed-window", 5, 3600, key="lasting")
    await store.apply([*checks, lasting], consume=True)
    clock.advance(59)
    await peek(store, lasting)
    assert len(store._entries) == 5  # noqa: SLF001
    clock.advance(1)
    assert (await peek(store, lasting)).remaining == 4
    assert len(store._entries) == 1  # noqa: SLF001


async def test_memory_store_uses_a_real_clock_by_default() -> None:
    store = MemoryStore()
    check = make("fixed-window", 1, 3600)
    assert (await hit(store, check)).allowed
    retry_after = (await hit(store, check)).retry_after
    assert retry_after is not None
    assert 3590 < retry_after <= 3600


async def test_closing_a_memory_store_forgets_everything(clock: Clock) -> None:
    store = MemoryStore(_clock=clock)
    await hit(store, make("gcra", 5, 60))
    await store.close()
    assert len(store._entries) == 0  # noqa: SLF001
