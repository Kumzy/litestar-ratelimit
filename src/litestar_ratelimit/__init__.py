"""litestar-ratelimit: an advanced, fully-typed rate-limiting plugin for Litestar.

Typical usage::

    from litestar import Litestar
    from litestar_ratelimit import RateLimit, RateLimitConfig

    config = RateLimitConfig(default_limit=RateLimit("100/minute"))
    app = Litestar(route_handlers=[...], middleware=[config.middleware])
"""

from litestar_ratelimit._keys import remote_address
from litestar_ratelimit.config import RateLimitConfig
from litestar_ratelimit.exceptions import RateLimitExceededError
from litestar_ratelimit.limits import RateLimit
from litestar_ratelimit.middleware import RateLimitMiddleware

__version__ = "0.1.0"

__all__ = (
    "RateLimit",
    "RateLimitConfig",
    "RateLimitExceededError",
    "RateLimitMiddleware",
    "__version__",
    "remote_address",
)
