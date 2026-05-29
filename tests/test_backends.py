"""Unit tests for the in-memory fixed-window rate-limit backend."""

import limits
import limits.aio.storage.memory as memory_storage
import pytest

from litestar_ratelimit.backends import InMemoryBackend, RateLimitBackend


class _Clock:
    """Controllable stand-in for the :mod:`time` module used by ``MemoryStorage``."""

    def __init__(self, now: float) -> None:
        self.now = now

    def time(self) -> float:
        return self.now


def test_conforms_to_backend_protocol() -> None:
    assert isinstance(InMemoryBackend(), RateLimitBackend)


async def test_allows_up_to_limit_then_blocks() -> None:
    backend = InMemoryBackend()
    item = limits.parse("3/minute")
    assert [await backend.hit(item, "client") for _ in range(3)] == [True, True, True]
    assert await backend.hit(item, "client") is False
    assert await backend.hit(item, "client") is False


async def test_window_stats_remaining_decrements() -> None:
    backend = InMemoryBackend()
    item = limits.parse("3/minute")
    remaining: list[int] = []
    for _ in range(3):
        await backend.hit(item, "client")
        remaining.append((await backend.window_stats(item, "client")).remaining)
    assert remaining == [2, 1, 0]


async def test_cost_consumes_multiple_units() -> None:
    backend = InMemoryBackend()
    item = limits.parse("5/minute")
    assert await backend.hit(item, "client", cost=3) is True
    assert (await backend.window_stats(item, "client")).remaining == 2
    # A second cost-3 hit would total 6 > 5, so it is rejected.
    assert await backend.hit(item, "client", cost=3) is False


async def test_keys_are_isolated() -> None:
    backend = InMemoryBackend()
    item = limits.parse("1/minute")
    assert await backend.hit(item, "alice") is True
    assert await backend.hit(item, "bob") is True
    assert await backend.hit(item, "alice") is False


async def test_window_resets_after_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock(1000.0)
    monkeypatch.setattr(memory_storage, "time", clock)
    backend = InMemoryBackend()
    item = limits.parse("2/minute")

    assert await backend.hit(item, "client") is True
    assert await backend.hit(item, "client") is True
    assert await backend.hit(item, "client") is False
    stats = await backend.window_stats(item, "client")
    assert stats.reset_time == 1060.0  # absolute epoch: created_at + 60s window
    assert stats.remaining == 0

    clock.now = 1061.0  # advance past the window
    assert await backend.hit(item, "client") is True
    assert (await backend.window_stats(item, "client")).remaining == 1
