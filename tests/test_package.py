"""Smoke tests for the litestar_ratelimit package skeleton."""

import litestar_ratelimit


def test_version_is_exposed() -> None:
    assert isinstance(litestar_ratelimit.__version__, str)
    assert litestar_ratelimit.__version__
