Limits and layers
=================

Several limits on one handler
-----------------------------

A handler can have any number of limits, each with its own window, algorithm and key. A request must pass all of them, and
uses no quota if one refuses it:

.. literalinclude:: examples/several_limits.py

How layers merge
----------------

Limits can be set on the app, routers, controllers and handlers. They merge by name, as ``dependencies`` do in Litestar: the
closest layer wins for the same name, and other names are kept.

.. literalinclude:: examples/layers.py

A limit without a name is named after its rate. So this route has **both** limits, and stays at 100 requests per minute:

.. code-block:: python

   app = Litestar(..., plugin_configs=[Limits("100/minute")])

   @get("/bulk", plugin_configs=[Limits("1000/minute")])

To loosen a limit, reuse its name, or drop all outer limits with ``replace=True``.

.. _shared-limits:

Sharing a limit between routes
------------------------------

Limits with the same ``scope``, name, rate and algorithm share one counter, whatever the route. Here, sales and stock reports use the
same 100 units per hour, and a PDF costs 10 of them:

.. literalinclude:: examples/shared.py

Exempting requests
------------------

- ``Limits.exempt()`` removes the outer limits from a layer.
- ``RateLimit(..., skip=...)`` skips one limit when a function of the request returns true.
- ``RateLimitPlugin(skip=...)`` does so for all limits, for example for internal traffic.
- ``RateLimitPlugin(enabled=False)`` turns everything off.
