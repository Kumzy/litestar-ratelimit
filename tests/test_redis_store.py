"""What only the Redis store does. The behaviour it shares with the others is in ``test_stores.py``."""

import asyncio
import contextlib
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from enum import IntEnum
from typing import Any
from urllib.parse import urlsplit

import pytest
from litestar.exceptions import ImproperlyConfiguredException, MissingDependencyException
from redis.asyncio import Redis, RedisCluster
from redis.exceptions import RedisError
from typing_extensions import override

from litestar_ratelimit import RateLimit, RateLimiter
from litestar_ratelimit._engine import Engine
from litestar_ratelimit._store import Check, Outcome, StoreError
from litestar_ratelimit.limits import Algorithm
from litestar_ratelimit.stores import _MAX_CONCURRENT_CALLS, RedisStore

ALGORITHMS: tuple[Algorithm, ...] = ("fixed-window", "moving-window", "sliding-window", "gcra")


@pytest.fixture
async def client(redis_url: str) -> AsyncIterator[Redis]:
    async with Redis.from_url(redis_url) as client:
        yield client


@pytest.fixture
async def prefix(client: Redis) -> AsyncIterator[str]:
    prefix = f"litestar-ratelimit-test:{uuid.uuid4()}:"
    yield prefix
    async for key in client.scan_iter(f"{prefix}*"):
        await client.delete(key)


@asynccontextmanager
async def serve(
    handler: Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]],
) -> AsyncIterator[str]:
    """Serve ``handler`` on a free port and yield its ``host:port``."""
    tasks: set[asyncio.Task[None]] = set()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task
        tasks.add(task)
        with contextlib.suppress(asyncio.CancelledError, ConnectionError):
            await handler(reader, writer)
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield f"127.0.0.1:{server.sockets[0].getsockname()[1]}"
    finally:
        server.close()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks)


async def never_answer(reader: asyncio.StreamReader, _: asyncio.StreamWriter) -> None:
    while await reader.read(1024):
        pass


async def hang_up(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    writer.close()


@pytest.mark.parametrize("decode_responses", [False, True])
async def test_works_whether_or_not_the_client_decodes(redis_url: str, prefix: str, *, decode_responses: bool) -> None:
    async with Redis.from_url(redis_url, decode_responses=decode_responses) as client:
        store = RedisStore(client)
        checks = [Check(prefix + algorithm, algorithm, 1, 3600, 1, 1) for algorithm in ALGORITHMS]
        for outcome in await store.apply(checks, consume=True):
            assert (outcome.allowed, outcome.remaining, outcome.retry_after) == (True, 0, None)
            assert isinstance(outcome.allowed, bool)
            assert isinstance(outcome.replenish_after, float)
        for outcome in await store.apply(checks, consume=True):
            assert (outcome.allowed, outcome.remaining) == (False, 0)
            assert outcome.retry_after
            assert 0 < outcome.retry_after <= 7200


async def test_survives_a_script_flush(client: Redis, prefix: str) -> None:
    store = RedisStore(client)
    check = Check(prefix, "gcra", 5, 3600, 5, 1)
    await store.apply([check], consume=True)
    await client.script_flush()
    (outcome,) = await store.apply([check], consume=True)
    assert outcome.remaining == 3


@pytest.mark.parametrize("algorithm", ALGORITHMS)
async def test_parallel_hits_never_exceed_the_limit(redis_url: str, prefix: str, algorithm: Algorithm) -> None:
    store = RedisStore.from_url(redis_url, timeout=10)
    check = Check(prefix, algorithm, 50, 86_400, 50, 1)
    results = await asyncio.gather(*(store.apply([check], consume=True) for _ in range(200)))
    await store.close()
    assert sum(outcome.allowed for (outcome,) in results) == 50


def named(url: str, name: str) -> str:
    return f"{url}{'&' if '?' in url else '?'}client_name={name}"


async def count_connections(client: Redis, name: str) -> int:
    return sum(connection["name"] == name for connection in await client.client_list())


@pytest.mark.parametrize("own_client", [True, False])
async def test_a_burst_neither_fails_nor_opens_many_connections(
    client: Redis, redis_url: str, prefix: str, *, own_client: bool
) -> None:
    name = f"litestar-ratelimit-{uuid.uuid4()}"
    async with Redis.from_url(named(redis_url, name)) as given:
        store = RedisStore.from_url(named(redis_url, name), timeout=10) if own_client else RedisStore(given, timeout=10)
        check = Check(prefix, "gcra", 5, 3600, 5, 1)
        results = await asyncio.gather(*(store.apply([check], consume=True) for _ in range(1000)))
        assert sum(outcome.allowed for (outcome,) in results) == 5
        # the pool keeps every connection it has opened
        assert 1 < await count_connections(client, name) <= _MAX_CONCURRENT_CALLS
        await store.close()


@pytest.mark.parametrize("steps", range(5))
async def test_cancelled_calls_give_their_place_back(steps: int) -> None:
    class Gated(Redis):
        gate = asyncio.Event()
        running = 0

        @override
        async def execute_command(self, *_: Any, **__: Any) -> list[object]:
            self.running += 1
            try:
                await self.gate.wait()
            finally:
                self.running -= 1
            return []

    def start(count: int) -> list[asyncio.Task[list[Outcome]]]:
        return [asyncio.create_task(store.apply([], consume=True)) for _ in range(count)]

    client = Gated()
    store = RedisStore(client, timeout=10)
    running, waiting = start(_MAX_CONCURRENT_CALLS), start(_MAX_CONCURRENT_CALLS)
    await asyncio.sleep(0.01)
    assert client.running == _MAX_CONCURRENT_CALLS

    # the waiting calls are cancelled at different points of being let in
    client.gate.set()
    for _ in range(steps):
        await asyncio.sleep(0)
    client.gate.clear()
    for task in waiting:
        task.cancel()
    await asyncio.gather(*waiting, return_exceptions=True)

    running += start(2 * _MAX_CONCURRENT_CALLS)
    await asyncio.sleep(0.01)
    assert client.running == _MAX_CONCURRENT_CALLS
    client.gate.set()
    await asyncio.gather(*running)


async def test_waiting_for_a_place_counts_towards_the_timeout_and_does_not_block_close() -> None:
    async with serve(never_answer) as address:
        store = RedisStore.from_url(f"redis://{address}", timeout=0.5)
        calls = [asyncio.create_task(store.apply([], consume=True)) for _ in range(2 * _MAX_CONCURRENT_CALLS)]
        await asyncio.sleep(0.1)
        async with asyncio.timeout(0.3):
            await store.close()
        async with asyncio.timeout(0.8):
            results = await asyncio.gather(*calls, return_exceptions=True)
        assert all(isinstance(result, StoreError) for result in results)
        await store.close()


async def test_every_key_expires_when_its_state_does(client: Redis, prefix: str) -> None:
    store = RedisStore(client)
    longest = {"fixed-window": 100, "moving-window": 100, "sliding-window": 200, "gcra": 30}
    checks = [Check(prefix + algorithm, algorithm, 10, 100, 10, 3) for algorithm in ALGORITHMS]
    # the state of this one is gone in less than the resolution of the clock, but Redis refuses an expiry of 0
    checks.append(Check(f"{prefix}tiny", "gcra", 1_000_000_000, 1, 1_000_000_000, 1))
    await store.apply(checks, consume=True)
    await store.apply(checks, consume=False)
    for algorithm in ALGORITHMS:
        seconds = await client.pttl(prefix + algorithm) / 1000
        lower = 100 if algorithm == "sliding-window" else longest[algorithm] - 5
        assert lower < seconds <= longest[algorithm], algorithm
    assert await client.pttl(f"{prefix}tiny") <= 1


async def test_states_expire_on_the_real_clock(client: Redis, prefix: str) -> None:
    store = RedisStore(client)
    checks = [Check(prefix + algorithm, algorithm, 2, 1, 2, 2) for algorithm in ALGORITHMS]
    outcomes = await store.apply(checks, consume=True)
    assert all(outcome.allowed for outcome in outcomes)
    await asyncio.sleep(2.1)
    assert [key async for key in client.scan_iter(f"{prefix}*")] == []


async def test_large_costs(client: Redis, prefix: str) -> None:
    store = RedisStore(client, timeout=10)
    check = Check(prefix, "moving-window", 20_000, 3600, 20_000, 19_999)
    (outcome,) = await store.apply([check], consume=True)
    assert (outcome.allowed, outcome.remaining) == (True, 1)
    assert await client.llen(prefix) == 19_999


async def test_enum_members_are_sent_as_numbers(client: Redis, prefix: str) -> None:
    class Units(IntEnum):
        BURST = 5
        COST = 3

    limiter = RateLimiter(Engine(RedisStore(client, timeout=10), prefix=prefix))
    limit = RateLimit("10/day", burst=Units.BURST)
    # a failure of the store would allow both and report the full quota
    decisions = [await limiter.hit(limit, "ann", cost=Units.COST) for _ in range(2)]
    assert [(decision.allowed, decision.remaining) for decision in decisions] == [(True, 2), (False, 2)]


async def test_refused_connection_is_a_store_error() -> None:
    async with serve(never_answer) as address:
        pass  # nothing listens there anymore
    store = RedisStore.from_url(f"redis://{address}")
    for call in (store.apply([], consume=True), store.reset("key")):
        with pytest.raises(StoreError) as caught:
            await call
        assert isinstance(caught.value.__cause__, (RedisError, OSError))
    await store.close()


async def test_lost_connection_is_a_store_error() -> None:
    async with serve(hang_up) as address:
        store = RedisStore.from_url(f"redis://{address}")
        with pytest.raises(StoreError):
            await store.apply([], consume=True)
        await store.close()


async def test_silent_server_is_a_store_error_after_the_timeout() -> None:
    async with serve(never_answer) as address:
        store = RedisStore.from_url(f"redis://{address}", timeout=0.1)
        for call in (store.apply([], consume=True), store.reset("key")):
            async with asyncio.timeout(1):
                with pytest.raises(StoreError) as caught:
                    await call
            assert isinstance(caught.value.__cause__, TimeoutError)
        await store.close()


async def test_error_reply_is_a_store_error(client: Redis, prefix: str) -> None:
    await client.set(prefix, "not a list")
    with pytest.raises(StoreError) as caught:
        await RedisStore(client).apply([Check(prefix, "moving-window", 5, 60, 5, 1)], consume=True)
    assert isinstance(caught.value.__cause__, RedisError)


async def test_cancellation_is_not_a_store_error() -> None:
    async with serve(never_answer) as address:
        store = RedisStore.from_url(f"redis://{address}", timeout=10)
        task = asyncio.create_task(store.apply([], consume=True))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await store.close()


async def test_bugs_are_not_store_errors() -> None:
    class Broken(Redis):
        @override
        async def execute_command(self, *_: Any, **__: Any) -> None:
            msg = "bug"
            raise TypeError(msg)

    with pytest.raises(TypeError, match="bug"):
        await RedisStore(Broken()).apply([], consume=True)


async def test_late_answer_is_not_taken_for_the_next_one(redis_url: str, prefix: str) -> None:
    url = urlsplit(redis_url)
    answering = asyncio.Event()
    answering.set()

    async def forward(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, gate: asyncio.Event | None) -> None:
        while data := await reader.read(65_536):
            if gate:
                await gate.wait()
            writer.write(data)
            await writer.drain()

    async def proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        redis_reader, redis_writer = await asyncio.open_connection(url.hostname, url.port or 6379)
        answers = asyncio.create_task(forward(redis_reader, writer, answering))
        try:
            await forward(reader, redis_writer, None)
        finally:
            # first, as this task may be cancelled while it waits
            redis_writer.close()
            answers.cancel()
            await asyncio.gather(answers, return_exceptions=True)

    check = Check(f"{prefix}first", "fixed-window", 5, 3600, 5, 1)
    credentials = url.netloc.rpartition("@")
    async with serve(proxy) as address:
        proxied = url._replace(netloc="".join((*credentials[:2], address))).geturl()
        store = RedisStore.from_url(f"{proxied}?max_connections=1", timeout=0.3)
        await store.apply([check], consume=True)
        answering.clear()
        with pytest.raises(StoreError):
            await store.apply([check], consume=True)
        answering.set()
        (outcome,) = await store.apply([replace(check, key=f"{prefix}second", cost=0)], consume=True)
        assert outcome.remaining == 5
        await store.close()


async def test_close_leaves_a_client_it_was_given_open(client: Redis) -> None:
    connection = await client.client_id()
    await RedisStore(client).close()
    assert await client.client_id() == connection


async def test_close_closes_its_own_client(client: Redis, redis_url: str) -> None:
    name = f"litestar-ratelimit-{uuid.uuid4()}"

    store = RedisStore.from_url(named(redis_url, name))
    await store.apply([], consume=False)
    assert await count_connections(client, name) == 1
    await store.close()
    async with asyncio.timeout(5):
        while await count_connections(client, name):  # noqa: ASYNC110 - the server cannot tell us
            await asyncio.sleep(0.01)


def test_cluster_is_rejected() -> None:
    with pytest.raises(ImproperlyConfiguredException, match="Cluster"):
        RedisStore(RedisCluster(host="127.0.0.1"))  # type: ignore[arg-type]


def test_missing_redis_names_redis_and_not_this_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "redis", None)
    monkeypatch.setitem(sys.modules, "redis.asyncio", None)
    with pytest.raises(MissingDependencyException) as caught:
        RedisStore.from_url("redis://localhost")
    assert "`pip install redis`" in str(caught.value)
    # pip would look for this package on PyPI, where it is not published
    assert "litestar-ratelimit" not in str(caught.value)


def test_importing_the_package_does_not_need_redis() -> None:
    code = "import sys; sys.modules['redis'] = None; import litestar_ratelimit; litestar_ratelimit.MemoryStore()"
    subprocess.run([sys.executable, "-c", code], check=True)  # noqa: S603


@pytest.mark.parametrize("timeout", [0, -1.0, float("nan")])
def test_a_timeout_that_always_fails_is_rejected(timeout: float) -> None:
    with pytest.raises(ImproperlyConfiguredException, match="timeout"):
        RedisStore.from_url("redis://localhost", timeout=timeout)


def test_a_closed_store_can_be_used_on_another_event_loop(redis_url: str) -> None:
    store = RedisStore.from_url(redis_url, timeout=10)
    check = Check(f"litestar-ratelimit-{uuid.uuid4()}", "gcra", 5, 1, 5, 0)

    async def lifespan() -> None:
        # more than run at once, as the semaphore binds to the loop when a call has to wait
        await asyncio.gather(*(store.apply([check], consume=True) for _ in range(3 * _MAX_CONCURRENT_CALLS)))
        await store.close()

    asyncio.run(lifespan())
    asyncio.run(lifespan())
