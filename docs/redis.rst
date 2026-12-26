Redis
=====

The default :class:`~litestar_ratelimit.MemoryStore` counts separately in each process. Use Redis as soon as you have more than
one worker:

.. code-block:: console

   $ pip install "litestar-ratelimit[redis] @ git+https://github.com/Kumzy/litestar-ratelimit"

The package is not on PyPI yet, so always give the URL of its repository.

.. literalinclude:: examples/redis_store.py

Each check is one atomic script, timed by the clock of the Redis server, so limits hold across workers and machines.

When Redis fails
----------------

If Redis fails or takes longer than ``timeout`` seconds, the error is logged, and ``on_store_error`` decides:

- ``"allow"`` (default) lets requests through without limits.
- ``"deny"`` responds ``503``.

It can also be set on one limit, for example to deny only logins: ``RateLimit("5/minute", on_store_error="deny")``.

What is stored
--------------

Identities, such as IPs or user IDs, are hashed before being stored. Without a ``secret``, someone who can read Redis could still check whether
a given IP or email is in it. Changing the secret resets all counters.

Several apps on one Redis database need different values of ``prefix``, or they may share counters. All keys expire by themselves.

Using your own client
---------------------

``RedisStore(client)`` uses an existing client, and leaves closing it to you. The store uses up to 50 connections at once, so a shared pool needs
that many on top of your own use.

Redis Cluster is not supported.
