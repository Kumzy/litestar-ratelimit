"""litestar-ratelimit: an advanced rate-limiting plugin for Litestar.

The public API is defined incrementally via Flow specs in ``.agents/specs/``.
This module currently exposes only the package version; the plugin, limit
declarations, algorithms, and storage backends are added in subsequent flows.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
