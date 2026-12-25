"""Advanced, fully-typed rate limiting for Litestar."""

from litestar_ratelimit._keys import remote_address
from litestar_ratelimit.exceptions import RateLimitExceededException
from litestar_ratelimit.limiter import Decision, RateLimiter
from litestar_ratelimit.limits import (
    Algorithm,
    CostFunc,
    KeyFunc,
    Limits,
    OnStoreError,
    RateFunc,
    RateLimit,
    SkipFunc,
)
from litestar_ratelimit.plugin import RateLimitPlugin
from litestar_ratelimit.stores import MemoryStore, RedisStore

__version__ = "0.1.0"

__all__ = (
    "Algorithm",
    "CostFunc",
    "Decision",
    "KeyFunc",
    "Limits",
    "MemoryStore",
    "OnStoreError",
    "RateFunc",
    "RateLimit",
    "RateLimitExceededException",
    "RateLimitPlugin",
    "RateLimiter",
    "RedisStore",
    "SkipFunc",
    "__version__",
    "remote_address",
)
