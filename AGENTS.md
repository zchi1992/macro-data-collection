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

Agents must create task branches with the `agent/` prefix and create PRs only through `.github/workflows/bot-pull-request.yml`, automatically after successful push CI or by manually dispatching the workflow. Do not use `gh pr create` or a direct PR creation API call. See [`docs/GITHUB_ACTIONS.md`](docs/GITHUB_ACTIONS.md) for the workflow inventory and local requirements.

## Security & Data Handling

Set local credentials in an untracked `.env` file. Never commit API keys, database passwords, or licensed source payloads. Preserve provider attribution and licensing notes; verify permitted storage and redistribution before enabling a source.

## Global Agent Guidelines

Cloud coding agents must load the shared guidance from `zchi1992/coding-agent-configs`; GitHub access alone does not load its files. At task start, use its existing checkout in the workspace or check it out into a temporary location outside this project using an authorized repository connection. Read its root `AGENTS.md` in full before repository work. For complex changes or multi-step plans, also read `.agent/PLANS.md` in full and follow its ExecPlan format and maintenance requirements. Before changing a GitHub repository, read `docs/SDLC.md`; load other shared `docs/` only when relevant.

Then read this repository's `AGENTS.md`. For project-specific conventions—including architecture, paths, commands, tests, and data handling—this file is authoritative over conflicting generic guidance in `coding-agent-configs`. Platform/system/developer instructions and explicit user requirements remain higher priority, and project guidance must not weaken applicable security or safety requirements. If shared guidance cannot be checked out or read, report the blocker and do not claim it was applied. Re-read any instruction file changed during a task before continuing.
