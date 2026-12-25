# litestar-ratelimit

Fully-typed rate-limiting **plugin for Litestar 3**: several algorithms, limits on every layer, and storage in memory or Redis.

- **Usage** → `docs/` (Sphinx, published on GitHub Pages); its examples in `docs/examples/` are tested
- **Design and decisions** → `docs/superpowers/specs/2026-12-25-ratelimit-engine-design.md`
- **Postponed features** → `docs/roadmap.rst`

## Essential commands

```bash
make install   # set up environment (uv sync --dev)
make test      # run pytest
make lint      # ruff check --fix + format
make check     # lint + pyrefly + test (run before committing)
make coverage  # tests with the coverage gate
make docs      # build the documentation
```

## Working agreements

- **Fully typed**: pyrefly strict preset; ship `py.typed`; avoid `Any` in public APIs.
- **TDD**: write tests before implementation; keep ≥95% coverage.
- **Keep it simple**: minimal, targeted changes. Everything public is exported from `__init__.py`; modules starting with `_` are private.
- `_redis.lua` repeats the arithmetic of `_algorithms.py`. Change both together; the store tests compare them.
- Litestar 3 is pinned to a git commit in `pyproject.toml` until it is released.
- Prefer the repo's real commands (`make ...`) over ad hoc invocations.
- Package import name is `litestar_ratelimit`; distribution name is `litestar-ratelimit`.
