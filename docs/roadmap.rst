Roadmap
=======

Features deliberately left out of the first version, and why.

.. list-table::
   :header-rows: 1
   :widths: 20 35 45

   * - Feature
     - What it does
     - Why it waits
   * - ``deduct_when``
     - Counts a request depending on its response
     - Needs a second store call, and parallel requests can exceed the limit. The injected limiter covers most cases
   * - ``X-RateLimit-*`` headers
     - Older names many clients read
     - The IETF names come first; can be added as an option
   * - Meta limits
     - Blocks clients that hit limits too often
     - An extra check on every request
   * - Custom stores
     - A public store interface
     - Each store must implement all four algorithms atomically; the interface should settle first
   * - Redis Cluster
     - Limits on a sharded Redis
     - One script's keys must share a slot, so limits with different keys need another design
   * - Memcached, MongoDB
     - More storage backends
     - No equivalent to one atomic script for all algorithms
   * - WebSockets
     - Limits on connections or messages
     - Refusal and headers work differently there
   * - CLI
     - Lists and resets limits
     - Not needed for enforcement
   * - Memory fallback
     - Limits in memory while Redis is down
     - Limits silently become per process
   * - Trusted proxy key
     - Client IP from ``X-Forwarded-For``, trusting only given networks
     - Servers already do this (uvicorn, hypercorn); easy to get dangerously wrong
   * - ``litestar-security`` adapter
     - Use our Redis store as the limiter of its account routes, which must be atomic across workers
     - Version 0.13.0 cannot be imported on Litestar 3
