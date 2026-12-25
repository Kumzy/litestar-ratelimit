"""The plugin to add to the application."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from litestar.di import Provider
from litestar.exceptions import ImproperlyConfiguredException
from litestar.plugins import ConfigurablePlugin, InitPlugin
from typing_extensions import override

from litestar_ratelimit._engine import Engine
from litestar_ratelimit._keys import remote_address
from litestar_ratelimit._middleware import RateLimitMiddleware
from litestar_ratelimit._store import StoreError
from litestar_ratelimit.limiter import RateLimiter
from litestar_ratelimit.limits import Limits
from litestar_ratelimit.stores import MemoryStore

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from litestar import Litestar
    from litestar.config.app import AppConfig

    from litestar_ratelimit.limits import Algorithm, KeyFunc, OnStoreError, SkipFunc
    from litestar_ratelimit.stores import RedisStore

_logger = logging.getLogger("litestar_ratelimit")


class RateLimitPlugin(InitPlugin, ConfigurablePlugin[Limits]):
    """Enforces the ``Limits`` in the ``plugin_configs`` of every layer, and provides ``RateLimiter`` by type.

    List it last, after plugins that add authentication, so that limits run before and after it as declared.

    Args:
        store: Where the counters are kept. Defaults to a ``MemoryStore``. It is closed on shutdown.
        key: Returns the client identity. Defaults to the client IP. Used by limits without their own ``key``.
        algorithm: Used by limits without their own ``algorithm``.
        skip: Returns true to exempt the whole request.
        headers: Send ``RateLimit`` and ``RateLimit-Policy``. ``Retry-After`` is always sent with a 429.
        on_store_error: When the store fails, ``"allow"`` logs it and lets requests through, ``"deny"`` responds 503.
        prefix: Prefix of the storage keys.
        secret: Keys the hash of identities, so that they cannot be guessed from the storage keys. At least 16 bytes.
        enabled: When false, nothing is limited and the injected ``RateLimiter`` always allows.

    Raises:
        ImproperlyConfiguredException: If a value is invalid.
    """

    def __init__(  # noqa: PLR0913
        self,
        *,
        store: MemoryStore | RedisStore | None = None,
        key: KeyFunc = remote_address,
        algorithm: Algorithm = "sliding-window",
        skip: SkipFunc | None = None,
        headers: bool = True,
        on_store_error: OnStoreError = "allow",
        prefix: str = "ratelimit",
        secret: str | bytes | None = None,
        enabled: bool = True,
    ) -> None:
        self._engine = Engine(
            store or MemoryStore(),
            algorithm=algorithm,
            on_store_error=on_store_error,
            prefix=prefix,
            secret=secret,
            enabled=enabled,
        )
        self._key = key
        self._skip = skip
        self._headers = headers

    @override
    def on_app_init(self, app_config: AppConfig) -> AppConfig:
        """Install the middleware, the injectable limiter and the closing of the store.

        Args:
            app_config: The configuration of the application.

        Returns:
            The same configuration.

        Raises:
            ImproperlyConfiguredException: If the application has another ``RateLimitPlugin``.
        """
        if sum(isinstance(plugin, RateLimitPlugin) for plugin in app_config.plugins) > 1:
            msg = "an application can have only one RateLimitPlugin"
            raise ImproperlyConfiguredException(msg)

        if self._engine.enabled:
            app_config.middleware.insert(0, self._middleware(before_auth=True))
            app_config.middleware.append(self._middleware(before_auth=False))

        limiter = RateLimiter(self._engine)
        # the outermost scope, so that providers of any scope can depend on it
        scope = app_config.dependency_scopes[0] if app_config.dependency_scopes else "app"
        app_config.dependencies[RateLimiter] = Provider(
            lambda: limiter, key=RateLimiter, scope=scope, sync_to_thread=False
        )
        # first, so that it closes after everything that may still use the limiter
        app_config.lifespan.insert(0, self._lifespan)
        return app_config

    def _middleware(self, *, before_auth: bool) -> RateLimitMiddleware:
        return RateLimitMiddleware(
            self._engine, before_auth=before_auth, key=self._key, skip=self._skip, headers=self._headers
        )

    @asynccontextmanager
    async def _lifespan(self, _: Litestar) -> AsyncIterator[None]:
        try:
            yield
        finally:
            try:
                await self._engine.store.close()
            except StoreError as error:
                _logger.error("The rate limit store could not be closed: %s", error)  # noqa: TRY400


# here because limits.py cannot import this module
Limits.plugin_class = RateLimitPlugin
