litestar-ratelimit
==================

Rate limiting for `Litestar <https://litestar.dev>`_ 3: four algorithms, limits on every layer, and storage in memory or
Redis.

.. literalinclude:: examples/quick_start.py

.. grid:: 1 1 2 3
   :gutter: 3
   :padding: 0

   .. grid-item-card:: Getting started
      :link: getting-started
      :link-type: doc

      Install the plugin, set your first limits and read the response headers.

   .. grid-item-card:: Limits and layers
      :link: layers
      :link-type: doc

      Limits on the app, routers, controllers and handlers, and how they merge.

   .. grid-item-card:: Algorithms
      :link: algorithms
      :link-type: doc

      Four ways to count, what each costs and when to use it.

   .. grid-item-card:: Users and plans
      :link: users
      :link-type: doc

      Limits per user, dynamic rates, costs, and limits before authentication.

   .. grid-item-card:: Redis
      :link: redis
      :link-type: doc

      One count for all your workers, and what happens when Redis fails.

   .. grid-item-card:: Recipes
      :link: recipes
      :link-type: doc

      Failed logins, custom responses, proxies, OpenAPI pages and tests.

.. toctree::
   :hidden:
   :caption: Guide

   getting-started
   layers
   algorithms
   users
   redis
   recipes

.. toctree::
   :hidden:
   :caption: Project

   reference
   roadmap
