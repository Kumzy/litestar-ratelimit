Users and plans
===============

By default, limits count per client IP. A ``key`` function counts per anything else, and a rate can itself be a function:

.. literalinclude:: examples/users.py

``key``, ``rate``, ``cost`` and ``skip`` functions take the request and can be sync or async. Sync ones run on the event loop, so they must not
block. A rate function can return ``None`` for no limit. When it returns another rate, the client starts a new counter.

Before or after authentication
------------------------------

After (default)
   ``request.user`` is available, but requests that fail authentication never reach the limit.

``before_auth=True``
   Every request that reaches a route counts, so floods of invalid tokens are limited. But ``request.user`` is not available, and
   using it gives a ``500``. The plugin's own ``key`` and ``skip`` also run at that point: if they use ``request.user``, give the limit its own, such as
   ``key=remote_address``.

Limits before and after authentication are checked separately. A request refused after authentication has already used its quota
before it, and a route with both makes two calls to the store.

.. important::

   List ``RateLimitPlugin`` last, after any plugin that adds authentication. This all concerns authentication set up on the app: on a router
   or controller, it always runs after the limits.

.. warning::

   Litestar's JWT authentication skips ``HEAD`` requests by default, and any path you exclude, such as ``/login``. A limit that uses
   ``request.user`` gives a ``500`` there. Use ``Limits(..., replace=True)`` on these routes, or a ``skip``.
