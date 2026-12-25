API reference
=============

Everything here can be imported from ``litestar_ratelimit``.

.. currentmodule:: litestar_ratelimit

Plugin
------

.. autoclass:: RateLimitPlugin

Limits
------

.. autoclass:: Limits
   :members: exempt

.. autoclass:: RateLimit

Stores
------

.. autoclass:: MemoryStore()

.. autoclass:: RedisStore(client, *, timeout=1.0)
   :members: from_url

Limiter
-------

.. autoclass:: RateLimiter()
   :members: hit, peek, reset

.. autoclass:: Decision()
   :members:

Errors
------

.. autoexception:: RateLimitExceededException
   :members: decisions

Functions and types
-------------------

.. autofunction:: remote_address

.. py:type:: Algorithm

   One of ``"sliding-window"``, ``"moving-window"``, ``"fixed-window"`` or ``"gcra"``. See :doc:`algorithms`.

.. py:type:: OnStoreError

   ``"allow"`` or ``"deny"``. See :doc:`redis`.

.. py:type:: KeyFunc

   Takes the request and returns the client identity, a ``str``. Sync or async, like the three below.

.. py:type:: RateFunc

   Takes the request and returns a rate, or ``None`` for no limit.

.. py:type:: CostFunc

   Takes the request and returns its cost, an ``int``.

.. py:type:: SkipFunc

   Takes the request and returns true when the limit, or the plugin, does not apply to it.
