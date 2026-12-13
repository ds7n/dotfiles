# Python Language Pack

Language-specific rules. Assumes the principles in the global CLAUDE.md.

## Toolchain
- Always use `uv run` for execution — never bare `python` or `python3`.
- `uv` for all package management — never pip, pipenv, or poetry.
- ruff for linting and formatting.
- mypy for type checking.
- pytest for testing.
- Target latest stable Python unless library constraints require otherwise.

## Style
- Google-style docstrings on all public functions and classes; at least a one-liner on private helpers too.
- Type annotations on all functions (args + return).
- Modern type syntax: `str | None`, `list[str]`, `dict[str, int]` — no `typing` imports unless needed (TypeVar, Protocol, etc.).
- Prefer `import x` over `from x import y` for clarity of origin; exception for typing constructs and deeply nested stdlib.
- Prefix private helpers with `_`.

## Data Modeling
- Prefer Pydantic BaseModel for data at boundaries / validation; stdlib `@dataclass` for simple internal containers.
- Pydantic v2 API only — no v1 compat (`model_dump` not `.dict()`, `model_validator` not `validator`).
- Use `@dataclass` for DTOs — never hand-rolled `__init__`.

## Error Handling
- Raise a specific exception for invalid input at API boundaries; return `None` only for legitimately-absent results.
- Catch specific exceptions — avoid bare `except Exception` except at top-level entry points.
- Keep try/except scope tight — wrap only the line(s) that can fail.
- Custom exception classes only when callers need to distinguish error types.
- Use `dict.get("key", default)` — assume untrusted dict inputs.

## Testing (pytest)
- Realize the global Testing Standards in pytest terms.
- Assert exact expected values, not weak predicates (`assert result == 42`, not `assert result`).
- Negative tests: `with pytest.raises(SpecificError, match="..."):` — assert the exception TYPE and message, never a bare `pytest.raises(Exception)`.
- Banned: `assert True`, no-assertion tests, tests that pass when the production call is deleted.
- Use fixtures for setup; mocks must drive a real assertion about the SUT, not assert the mock's own calls alone.
- Mutation testing (mutmut/cosmic-ray) for critical-tier code where feasible.

## Architecture / Stack
- Default stack: Pydantic, SQLite, FastAPI, Typer, loguru.
- Logging: loguru; file logging always verbose.
- Prefer raw SQL for SQLite; ORM only when complexity warrants it.
- Pydantic Settings for configuration, `.env` for secrets.
- Sync unless async provides real benefit (I/O, concurrency).
- CLI (Typer): short `-x` flags alongside `--long`, `-h` help, colorized output.
