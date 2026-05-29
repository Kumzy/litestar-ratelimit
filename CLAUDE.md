# litestar-ratelimit

Advanced, fully-typed rate-limiting **plugin for Litestar** — a more capable alternative to Litestar's built-in `RateLimitMiddleware` (multiple algorithms, pluggable storage backends, and configuration at the app / controller / handler levels).

This project uses **Flow** for context-driven development. Authoritative project context lives in `.agents/` (local-only, not committed):

- **Product & scope** → `.agents/product.md`
- **Tech stack** → `.agents/tech-stack.md`
- **API & quality guidelines** → `.agents/product-guidelines.md`
- **Workflow & commands** → `.agents/workflow.md`
- **Patterns (read before new work)** → `.agents/patterns.md`
- **Index** → `.agents/index.md`

## Essential commands

```bash
make install   # set up environment (uv sync --dev)
make test      # run pytest
make lint      # ruff check --fix + format
make check     # lint + mypy + pyright + test (run before committing)
```

## Working agreements

- **Fully typed**: strict mypy + pyright; ship `py.typed`; avoid `Any` in public APIs.
- **TDD**: write tests before implementation; keep ≥80% coverage.
- **Task memory**: tracked in Beads (`bd`, local-only/stealth). Use `bd ready` and `/flow:flow-status`.
- **Minimal, targeted changes**; document tech-stack changes in `.agents/tech-stack.md` *before* implementing.
- Prefer the repo's real commands (`make ...`) over ad hoc invocations.
- Package import name is `litestar_ratelimit`; distribution name is `litestar-ratelimit`.
