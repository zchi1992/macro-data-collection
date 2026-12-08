# Repository Guidelines

## Project Structure & Module Organization

This Python 3.13 project collects and versions cross-asset market and macro data. Application code is under `src/asset_data/`: provider adapters, domain models, registry, orchestration, quality checks, storage, and CLI. The read-only client lives in `src/asset_data_client/`. Provider, instrument, schedule, and quality configuration is in `config/`; Alembic migrations are in `migrations/`; operational and schema documentation is in `docs/`. Unit tests are in `tests/unit/`, PostgreSQL integration tests in `tests/integration/`, and deterministic provider responses in `tests/fixtures/`.

## Build, Test, and Development Commands

Use uv and Python 3.13. Install dependencies with `uv sync --frozen`. Start the local database with `docker compose up -d postgres`, then initialize it with `uv run asset-data db upgrade` and `uv run asset-data registry sync`.

Run `uv lock --check` to verify the lockfile, `uv run ruff check .` for linting, and `uv run pyright` for strict type checks. Run unit tests with `uv run pytest -m "not integration"`. Run database integration tests with `uv run pytest -m integration`; Docker must be available. Use `uv run pytest` for the full suite.

## Coding Style & Naming Conventions

Use four spaces, 100-character lines, and Python 3.13 syntax. Follow Ruff's configured rules (E, F, I, UP, B, SIM, RUF) and strict Pyright checking. Use `snake_case` for modules/functions, `PascalCase` for classes, and descriptive provider IDs and canonical instrument IDs in YAML. Keep provider symbols in registry mappings, not in downstream-facing identifiers.

## Testing Guidelines

Use pytest. Name tests `test_<behavior>.py` and individual tests `test_<specific_behavior>`. Adapter tests should use fixtures and stub HTTP clients rather than live network calls. Add integration coverage only for behavior that requires PostgreSQL. Keep credentials out of fixtures and test output.

## Commit & Pull Request Guidelines

Recent history mixes imperative summaries with a conventional commit (for example, `docs: add quant data platform migration plan`). Prefer `type: concise imperative summary`, such as `feat: add ECB series mapping` or `fix: preserve raw payload on parser error`. Pull requests should explain the data or schema impact, list validation commands and results, link relevant context, and update source/schema/operations documentation when behavior or collection status changes. Include logs or screenshots only when they clarify an operational or user-visible change.

## Security & Data Handling

Set local credentials in an untracked `.env` file. Never commit API keys, database passwords, or licensed source payloads. Preserve provider attribution and licensing notes; verify permitted storage and redistribution before enabling a source.
