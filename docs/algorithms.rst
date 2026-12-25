Algorithms
==========

.. list-table::
   :header-rows: 1
   :widths: 24 30 46

   * - Algorithm
     - Good for
     - Trade-off
   * - ``"sliding-window"`` (default)
     - Most APIs
     - An estimate, which can let through up to almost twice the limit
   * - ``"moving-window"``
     - Strict, small limits such as login attempts
     - Exact, but stores one entry per request
   * - ``"fixed-window"``
     - Simple quotas
     - The cheapest, but allows twice the limit around the end of a window
   * - ``"gcra"``
     - Smooth traffic with controlled bursts
     - A steady rate, plus a burst

Set the default with ``RateLimitPlugin(algorithm=...)``, or choose one for a limit:

.. literalinclude:: examples/algorithms.py

A refused request never uses quota, with any of them.

Sliding window
--------------

Counts requests in the current and the previous window, and weighs the previous one by how much of it is still in the last
``w`` seconds. It needs only two counters and is accurate for steady traffic.

It assumes that requests were spread evenly over the previous window. If a client sent them all at its end, almost twice the limit can
fit in the time of one window. For small limits, ``Retry-After`` can also exceed the window: up to two minutes for ``1/minute``.

Moving window
-------------

Keeps the time of every request, and allows a new one when fewer than the limit are in the last ``w`` seconds. This is exact at any moment.
Its memory and time grow with the limit, so avoid it for limits in the tens of thousands.

Fixed window
------------

Counts requests in a window that starts with the first one. A client can use its quota at the end of a window, then again at
the start of the next.

GCRA
----

Allows ``burst`` requests at once, then one each time ``window / amount`` has passed: ``RateLimit("100/minute", burst=10)`` allows 10 at once, then
one every 0.6 seconds. It is a token bucket that stores a single small state. Without ``burst``, the burst is the whole amount.
