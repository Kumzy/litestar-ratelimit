Recipes
=======

Counting only failed logins
---------------------------

Ask for a :class:`~litestar_ratelimit.RateLimiter` in a handler or a dependency to count something else than requests:

.. literalinclude:: examples/failed_logins.py

- Without a ``scope``, every use of the same rate shares one counter, unlike limits on routes. Give each purpose its own scope.
- The ``key``, ``cost`` and ``skip`` of a ``RateLimit`` are ignored here: pass the identity and the cost to ``hit``.
- Attempts sent at the same moment can all pass ``peek`` before any is counted. For a hard cap, call ``hit`` first and ``reset`` on success.

Custom responses
----------------

.. literalinclude:: examples/custom_response.py

Pass ``exc.headers`` on, or clients will not get ``Retry-After``.

Behind a proxy
--------------

The client IP is that of the proxy until your server is told to trust it, for example with uvicorn:

.. code-block:: console

   $ uvicorn app:app --proxy-headers --forwarded-allow-ips 10.0.0.5

``X-Forwarded-For`` is never read by the plugin, because clients can forge it. Clients without an address, as with a Unix socket, all
share one counter.

OpenAPI pages and static files
------------------------------

App-level limits apply to them too. To exempt them:

.. code-block:: python

   RateLimitPlugin(skip=lambda request: request.url.path.startswith(("/schema", "/static")))

Tests
-----

Turn limits off with ``RateLimitPlugin(enabled=False)``; an injected ``RateLimiter`` then always allows. To test the limits themselves, create the app
in a fixture, so that each test starts with a new ``MemoryStore``.

Things to know
--------------

- Create one plugin per app: when an app shuts down, it closes the plugin's store.
- The plugin needs the first and last places among the app's middleware, so it cannot be combined with other middleware that requires them
  through ``MiddlewareConstraints``.
