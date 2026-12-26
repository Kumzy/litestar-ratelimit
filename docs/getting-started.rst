Getting started
===============

Install
-------

.. note::

   Litestar 3 has not been released yet. Until it is, install the commit of its ``main`` branch that this package is
   tested with. This package is not on PyPI yet: install it from its repository, never by its name alone.

.. code-block:: console

   $ pip install "litestar @ git+https://github.com/litestar-org/litestar@547cb2c57eb6419c6f35c7d030b414bc649c3268"
   $ pip install "litestar-ratelimit @ git+https://github.com/Kumzy/litestar-ratelimit"

To use Redis, install it with the ``redis`` extra, as shown in :doc:`redis`.

First limits
------------

Add the plugin to the app, and declare :class:`~litestar_ratelimit.Limits` in the ``plugin_configs`` of any layer:

.. literalinclude:: examples/quick_start.py

By default, each limit counts per client IP and per route. Each method and path of a handler counts on its own; give the
limit a :ref:`scope <shared-limits>` to count them together.

Rates
-----

A rate is ``<count>/<unit>`` or ``<count> per <n> <unit>s``, with units from ``second`` to ``week``. Separate several rates
with ``;`` or ``,``:

- ``10/second``
- ``100 per 5 minutes``
- ``1000/30 days``
- ``50/hour;200/day``

When a request has several limits, all are checked before any is consumed, so a refused request uses no quota.

Responses
---------

When the only limit of a route is ``5/minute``, a request over it gets:

.. code-block:: http

   HTTP/1.1 429 Too Many Requests
   Retry-After: 42
   RateLimit-Policy: "5/minute";q=5;w=60
   RateLimit: "5/minute";a=0;w=42

``RateLimit-Policy`` lists the limits: ``q`` requests per ``w`` seconds. ``RateLimit`` tells that ``a`` requests are available, and
that no more will be for ``w`` seconds. Allowed responses have both headers too. They follow `draft 12
<https://datatracker.ietf.org/doc/draft-ietf-httpapi-ratelimit-headers/>`_ of the IETF standard; turn them off with
``RateLimitPlugin(headers=False)``.

What is not limited
-------------------

``OPTIONS`` requests, WebSockets and ASGI handlers are not limited, even if they declare limits. Requests that match no route
are not counted.
