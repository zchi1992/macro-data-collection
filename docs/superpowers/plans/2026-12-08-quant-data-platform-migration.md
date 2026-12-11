# quant-data-platform Migration Implementation Plan


This ExecPlan is maintained under `.agent/PLANS.md`. Keep Progress, Surprises & Discoveries, Decision Log, and Outcomes & Retrospective current throughout implementation. Apply `AGENTS.md`, `.agent/shared/docs/SDLC.md`, and `docs/GITHUB_ACTIONS.md` before changing the repository. Use isolated `agent/<task-description>` branches and create PRs through the bot workflow for human review.

**Goal:** Migrate `macro-data-collection` into the independently usable `quant-data-platform` data platform, responsible for source ingestion, cleaning, standardization, quality control, versioned storage, and release of research datasets.

**Architecture:** Keep source adapters and domain semantics, but replace PostgreSQL as the operational and canonical store with private R2 object storage, Parquet datasets, and JSON manifests. A single GitHub Actions scheduled/manual workflow wakes a config-driven scheduler; data jobs and the project CLI decide what is due, retry or backfill missed work, and publish validated versions. Consumers read R2 directly; the project does not provide a query API.

**Tech Stack:** Python 3.13, uv, Pydantic, PyArrow/Parquet, boto3 S3-compatible R2 API, GitHub Actions, pytest, Ruff, Pyright.

**Spec:** This document contains the migration decisions required for implementation. Update `docs/architecture.md` and `docs/operations.md` as the corresponding behavior is implemented.

## Purpose / Big Picture


Before migration, the repository is a Python cross-asset collection application with PostgreSQL canonical records, local raw archives, and a database-backed client. Its initial macro-data name understates the existing market-data scope. After migration, it becomes an independent data platform covering collection, cleaning, standardization, quality checks, private R2 storage, and versioned dataset publication. Any downstream application can read its files directly. Fundamental and index datasets receive contracts first; their collectors can be added later.

The highest priorities are data contracts, recoverable R2 publication, partition layout, and scheduling. The first milestone includes Tasks 1–3 and proves publication and scheduler recovery with fixtures. The second milestone integrates collection and readers in Tasks 4–5. The third migrates historical data in Task 6. Renaming is the final milestone in Task 7, after the data path has been accepted.

## Progress


- [x] (2026-12-11) Reconciled the plan with shared guidance revision `ef567b669a013b4f68941261e4593a899c90288d` and the installed CI and bot PR workflows.
- [ ] Complete milestone 1, contracts, R2 publication, and scheduling (Tasks 1–3).
- [ ] Complete milestone 2, collection and direct readers (Tasks 4–5).
- [ ] Complete milestone 3, historical migration and reconciliation (Task 6).
- [ ] Complete milestone 4, naming and compatibility (Task 7).

## Surprises & Discoveries


The current repository already has `.github/workflows/ci.yml` and `.github/workflows/bot-pull-request.yml`. CI initializes PostgreSQL 18 and runs the full suite. The bot workflow matches the adopted shared template. Migration must account for these installed workflows instead of assuming initial onboarding.

## Decision Log


On 2026-12-11, rebased PR #9 onto main and adopted installed local configuration, the initialize-project skill, and the shared ExecPlan structure and recorded workflow ownership locally. Repository-specific guidance takes precedence over generic guidance according to the owner's instruction. GitHub Actions performs bot PR creation using environment-scoped credentials, while collection uses its own workflow and provider/R2 credentials. This lets cloud agents request bot PRs without requiring the App private key in the coding environment.

Retain raw batches and all objects referenced by published releases. Market and fundamental revisions are assumed infrequent, with bounded overlap rather than full-history refreshes. Keep provider-supplied adjusted and unadjusted prices with explicit semantics. These decisions preserve reproducibility without requiring continuous historical re-collection.

## Outcomes & Retrospective


This revision updates the implementation plan and repository guidance. Runtime migration remains pending. A completed milestone must record the observed commands, outputs, remaining limitations, and rollback evidence here before its PR is handed to the owner.

## Context, scope, and recovery


Retain the provider adapters in `src/asset_data/adapters/`, canonical identifiers and provider mappings, quality rules, deterministic fixtures, and established collection semantics. Refactor `src/asset_data/orchestration/`, storage, settings, the CLI, and `src/asset_data_client/` around object storage and manifests. Retire PostgreSQL from ordinary runtime and the old cron/launchd entry points only after equivalent behavior, migration reconciliation, and rollback copies are verified. Preserve legacy exports and compatibility wrappers for the documented transition period.

A canonical ID is the project's stable instrument or series identifier; provider-specific symbols map to it through the registry. R2 is an S3-compatible object store. Parquet is a typed columnar file format. A release manifest lists the immutable files that comprise a complete dataset snapshot. A release must include unchanged partitions as well as newly written ones, so pinned reads remain complete.

Store raw payloads under `raw/{provider}/{dataset}/{run_id}/{sha256}` and standard objects under `standard/{dataset}/schema=v1/year=YYYY/month=MM/{sha256}.parquet` for market bars. Sparse series use year-only partitions. Choose year-only partitions for fundamental/index records initially, using observation or effective date as defined in their schema. Preserve UTC ingestion and availability times alongside source dates. Define business keys for bars (source, instrument, interval, timestamp, adjustment), observations (source, series, observation date, vintage), facts (source, instrument, metric, period, filing/version), and index membership/weights (source, index, constituent, effective date, version).

For example, `catalog/market_bars/latest.json` contains `{"release_id":"run-20261211-001","manifest_key":"catalog/market_bars/releases/run-20261211-001.json","schema_version":1}`. Readers resolve that immutable manifest once per request. Publish a complete manifest only after verifying referenced file hashes and schemas. Serialize all publishers, including manual CLI writers, using a tested lock or compare-and-swap mechanism. Prove the chosen mechanism against the configured S3-compatible backend before enabling concurrent writers. GitHub workflow concurrency alone does not serialize local processes.

On retry, reuse stable task keys and compare payload hashes. Leave the prior pointer active on failure. Recovery selects a previously verified manifest and updates the pointer under the same publication guard. Keep PostgreSQL dumps and raw archives until the owner accepts reconciliation; restore the prior runtime configuration and resume the old collector if cutover fails.

## Concrete execution and validation


Run commands from the repository root. Install with `uv sync --frozen`, then establish a baseline with `uv lock --check`, `uv run ruff check .`, `uv run pyright`, and `uv run pytest -m "not integration"`. For database checks, run `docker compose up -d postgres`, `uv run asset-data db upgrade`, `uv run asset-data registry sync`, and `uv run pytest -m integration` with a disposable database configuration. Each command must exit successfully; record actual counts rather than assumed totals.

Tasks below name the implementation files and focused tests. Before Task 7 renames entry points, expose scheduler commands under `asset-data`; introduce `quant-data` with the rename and compatibility wrappers. Scheduler persistence in R2 must store task attempts, next eligible retry, and the last published checkpoint. Persist per-run reports in R2 and expose summaries and sanitized logs in Actions. When publication succeeds but checkpoint persistence fails, recovery must detect the existing release by task key before retrying publication.

Create new task branches with the `agent/` prefix. Read installed `.agent/shared/docs/` guidance without fetching the central repository during ordinary work. After each task branch passes its checks, push it and dispatch `bot-pull-request.yml` from `main` using the command in `docs/GITHUB_ACTIONS.md`. Verify the resulting PR author and Actions results. The owner reviews and merges each accepted milestone. Update the workflow inventory when adding collection scheduling or changing CI. Keep the PostgreSQL integration job until legacy migration coverage has a replacement; document the final split of object-store and legacy database checks in Task 6.

## Global Constraints


- The first milestone covers existing Treasury, NY Fed, FRED, ECB, and Coinbase sources plus manual Wind CSV/Parquet import.
- R2 is private; local configuration and GitHub Actions Secrets contain credentials, never committed files.
- Standard releases use immutable Parquet objects plus immutable release manifests and a per-dataset `latest.json` pointer.
- A failed or incomplete file/schema validation must not update `latest.json`; partial source success may publish with explicit missing/failure and freshness status.
- Keep raw batches and all standard objects referenced by a release; automatic cleanup is limited to abandoned temporary uploads.
- Market bars store provider-supplied unadjusted and adjusted values separately with adjustment semantics; do not synthesize a missing adjusted series in v1.
- Assume market and fundamental history revisions are infrequent: do not schedule full-history refreshes; use bounded overlap for gap detection and publish changed records as new versions. Low-frequency revisable macro series use configured bounded lookback.
- Wind upload is manual and subject to data-use authorization; do not put Wind credentials or exports in GitHub.
- Downstream consumers read files/manifests directly. Do not build a query API or application-specific exporter in this migration.

## Review Focus


- A failed upload or interrupted release must leave the prior `latest.json` usable; cover with release-store fault-injection tests.
- DST, holidays, delayed upstream publication, and missed scheduled invocations must not permanently skip due work; cover with deterministic scheduler tests using an injected clock.
- Retried runs and overlapping windows must not duplicate records or lose revisions; cover with content-hash and business-key tests.
- Partial source failure must be visible in the release status and freshness metadata; test success+failure in one schedule cycle.
- Historical reads must respect `available_at` and distinguish official vintages from platform ingestion snapshots; test point-in-time queries before/after availability.

---

### Task 1: Define data contracts and dataset schemas


**Files:**
- Create: `config/schemas/market_bars.v1.json`
- Create: `config/schemas/series_observations.v1.json`
- Create: `config/schemas/fundamental_facts.v1.json`
- Create: `config/schemas/index_constituents.v1.json`
- Create: `config/schemas/index_weights.v1.json`
- Modify: `src/asset_data/domain.py`, `config/instruments.yaml`, `docs/architecture.md`, `docs/database_schema.md`
- Test: `tests/unit/test_dataset_schemas.py`, `tests/unit/test_domain.py`

**Interfaces:**
- Consumes existing `MarketBar`, `SeriesObservation`, and registry IDs.
- Produces versioned schema definitions and validation helpers; no new provider collectors for fundamental or index datasets in this task.

- Test that a market bar can carry both provider-supplied unadjusted and adjusted prices with an explicit adjustment type, and that missing adjusted values remain null.
- Test required time fields and timezone validation for series observations and the proposed fundamental/index records.
- Define stable business keys and field meanings for all five datasets; preserve source ID, canonical instrument ID, ingestion/run ID, quality status, and schema version.
- Run `uv run pytest tests/unit/test_dataset_schemas.py tests/unit/test_domain.py`; both pass.
- Commit as `feat: define versioned dataset contracts`.

### Task 2: Implement R2 raw storage, Parquet partitions, and release catalog


**Files:**
- Create: `src/asset_data/storage/object_store.py`
- Create: `src/asset_data/storage/parquet.py`
- Create: `src/asset_data/storage/catalog.py`
- Modify: `src/asset_data/settings.py`, `.env.example`, `pyproject.toml`, `uv.lock`
- Test: `tests/unit/test_object_store.py`, `tests/unit/test_release_catalog.py`, `tests/unit/test_parquet_layout.py`

**Interfaces:**
- `ObjectStore.put_immutable(key: str, body: bytes, metadata: Mapping[str, str]) -> StoredObject`
- `ObjectStore.get(key: str) -> bytes`
- `ReleaseCatalog.publish(dataset_id: str, release: DatasetRelease) -> None`
- `ReleaseCatalog.resolve(dataset_id: str, release_id: str | None = None) -> DatasetRelease`
- `DatasetRelease` lists immutable file keys, SHA-256, row count, date bounds, schema version, source runs, quality report, and per-source outcomes/freshness.

- Test that an existing immutable object cannot be overwritten and its digest is verified on read.
- Test partitioning: `market_bars` by year/month; sparse `series_observations` by year. Do not partition by instrument ID.
- Test manifest-first publication: upload files and manifest, validate them, then update `latest.json`; injected failure before pointer update leaves the previous release resolvable.
- Add PyArrow and boto3 dependencies, R2 endpoint/bucket/credentials settings, and local S3-compatible test configuration without storing secrets.
- Run `uv run pytest tests/unit/test_object_store.py tests/unit/test_release_catalog.py tests/unit/test_parquet_layout.py`; all pass.
- Commit as `feat: add R2 parquet release storage`.

### Task 3: Build config-driven scheduling and GitHub Actions runner


**Files:**
- Create: `src/asset_data/orchestration/planner.py`
- Create: `src/asset_data/orchestration/state.py`
- Create: `config/schedules.yaml`
- Create: `.github/workflows/collect-data.yml`
- Modify: `src/asset_data/orchestration/schedule.py`, `src/asset_data/cli/app.py`, `scripts/cron.example`, `scripts/com.crossasset.collect.plist`
- Test: `tests/unit/test_schedule_planner.py`, `tests/unit/test_schedule_state.py`, `tests/unit/test_cli.py`

**Interfaces:**
- `plan_due_jobs(now: datetime, schedules: Sequence[DatasetSchedule], state: ScheduleState) -> SchedulePlan`
- `SchedulePlan` contains due, waiting, skipped, and retry jobs with a reason and stable task key.
- Stable task key: `provider_id/dataset_id/instrument_id/target_period`; checkpoint advances only after the corresponding data release is published.

- Support schedule configuration for timezone, calendar, earliest check, polling interval, retry delays, deadline, bounded lookback, and release window.
- Test DST transitions, exchange holidays, not-yet-published data, missed hourly invocations, retry deadline, and duplicate invocation with a fixed clock.
- Add `asset-data schedule preview --now <ISO-8601>` to show due/waiting/skipped/retry jobs and reasons without network or storage writes. Task 7 introduces the `quant-data` entry point.
- Add GitHub Actions hourly UTC wakeup and `workflow_dispatch`; workflow calls the project scheduler, uses GitHub Secrets for R2/provider credentials, limits job duration, and uses concurrency to prevent simultaneous publishers.
- Preserve existing market/crypto behavior as explicit schedule entries; move provider release timing into config rather than workflow YAML.
- Run `uv run pytest tests/unit/test_schedule_planner.py tests/unit/test_schedule_state.py tests/unit/test_cli.py`; all pass.
- Commit as `feat: schedule dataset collection jobs`.

### Task 4: Refactor ETL and add manual Wind file ingestion


**Files:**
- Create: `src/asset_data/ingestion/file_import.py`
- Create: `config/import_mappings/`
- Modify: `src/asset_data/orchestration/service.py`, `src/asset_data/adapters/base.py`, `src/asset_data/quality/engine.py`, `src/asset_data/cli/app.py`
- Test: `tests/unit/test_file_import.py`, `tests/unit/test_collection_service.py`, `tests/unit/test_quality.py`

**Interfaces:**
- `import_file(path: Path, mapping: ImportMapping, run_id: str) -> RawDatasetBatch`
- Pipeline stages use Task 1 domain records, Task 2 object store/catalog, and Task 3 job/run IDs.
- Each job outcome records source, dataset, target period, status, counts, error class/message, raw object key, and freshness.

- Persist every HTTP response and uploaded local file to immutable raw storage before parsing; capture request/export metadata, fetched time, content type, hash, parser and mapping versions.
- Map CSV/Parquet columns explicitly to canonical fields; reject unknown IDs, invalid dates/timezones, incompatible units, and unmapped required fields; preserve nulls instead of substituting data.
- Apply schema and quality rules, deduplicate on dataset business keys, skip identical content hashes, and retain changed records as new versions.
- Allow a dataset release with successful and failed sources when at least one valid update exists; mark missing ranges and last-success timestamps in the release manifest. Validation failure for a file blocks that file from the release.
- Test local Wind sample import and ensure a repeated import is idempotent.
- Run `uv run pytest tests/unit/test_file_import.py tests/unit/test_collection_service.py tests/unit/test_quality.py`; all pass.
- Commit as `feat: standardize API and local file ingestion`.

### Task 5: Replace database reader with direct R2 dataset client


**Files:**
- Create: `src/quant_data_client/`
- Modify: `src/asset_data_client/client.py`, `src/asset_data_client/__init__.py`, `src/asset_data/storage/__init__.py`
- Test: `tests/unit/test_dataset_client.py`, `tests/unit/test_client_compat.py`

**Interfaces:**
- New `QuantDataClient` resolves latest or fixed releases and reads only requested Parquet partitions.
- Keep existing history, latest, freshness, revision, and instrument-list methods with DataFrame results during the compatibility period; do not require a running API server.
- Client accepts R2 settings or an injected object-store implementation for tests.

- Test latest and fixed-release reads, projection/date filtering, quality filtering, freshness, and version metadata.
- Test vintage queries enforcing `available_at <= cutoff`; ingestion snapshots are unavailable before their first ingestion time.
- Keep `AssetDataClient` import compatibility by forwarding to `QuantDataClient` and emitting a deprecation warning.
- Run `uv run pytest tests/unit/test_dataset_client.py tests/unit/test_client_compat.py`; all pass.
- Commit as `feat: read versioned parquet datasets`.

### Task 6: Migrate PostgreSQL and raw archive data


**Files:**
- Create: `scripts/migrate_postgres_to_r2.py`
- Create: `tests/migration/`
- Modify: `docs/operations.md`, `docs/downstream_access.md`, `docker-compose.yml`, `.github/workflows/ci.yml`, `pyproject.toml`
- Test: `tests/migration/test_postgres_export.py`, `tests/migration/test_migration_reconciliation.py`

**Interfaces:**
- Migration tool reads a PostgreSQL dump/source and local raw root, writes only to a specified staging R2 prefix, emits a reconciliation report, and never changes production `latest.json`.
- Report includes table counts, unique business keys, versions, raw-object counts/digests, missing references, and sampled query comparisons.

- Export registry, all canonical record versions, runs/items, quality issues, payload manifests, and each referenced raw object.
- Run dry-run and staging migration; reconcile counts, hashes, current-source selection, revisions and representative point-in-time queries.
- Add an explicit cutover runbook: pause writes, export final delta, reconcile again, change runtime configuration, run one scheduled collection and one fixed-release read; retain old PostgreSQL and raw files as rollback copies.
- Remove PostgreSQL from normal runtime, CI services, Docker startup, and required runtime dependencies only after the migration command has an isolated legacy dependency group.
- Run `uv run pytest tests/migration`; migration tests pass against a disposable PostgreSQL fixture.
- Commit as `feat: migrate canonical history to R2`.

### Task 7: Rename project after data path is accepted


**Files:**
- Modify: `pyproject.toml`, `src/asset_data/`, `src/asset_data_client/`, `src/quant_data_client/`, `.env.example`, `README.md`, `docs/`, `scripts/`, `.github/workflows/ci.yml`
- Test: `tests/unit/test_legacy_entrypoints.py`, full unit suite

- Rename distribution to `quant-data-platform`, primary Python package to `quant_data`, CLI to `quant-data`, client to `QuantDataClient`, and environment prefix to `QUANT_DATA_`.
- Retain `asset_data`, `asset_data_client`, and `asset-data` compatibility wrappers for one release with deprecation warnings.
- Update README, architecture, operations, source matrix, scripts, Docker labels/service names, and CI references. Document Actions setup: add repository Secrets, enable workflow, run manually from Actions, inspect run steps/logs, and retrieve durable run/quality reports from R2.
- Remove obsolete PostgreSQL setup instructions from the normal quick start; keep migration-only instructions.
- Run `uv lock --check`, `uv run ruff check .`, `uv run pyright`, and `uv run pytest -m "not integration"`; all pass.
- Commit as `refactor: rename project to quant-data-platform`.

## Milestone Acceptance


The migration is accepted when all existing sources collect and publish through R2; a Wind sample file enters the same ETL path; latest and pinned releases are directly readable; schedule preview and GitHub Actions scheduled/manual runs work; late/missed jobs are retried from R2 state; partial success is visible; release failures never move the latest pointer; migrated history reconciles with PostgreSQL; ordinary runtime and downstream reading require no PostgreSQL; and legacy names work with deprecation warnings during the compatibility window.

## Revision note


Refreshed after PR #10 merged to use local shared copies, the installed initialization skill, the current template paths, and agent-prefixed branches for future work. PR #9 retains its source branch under the owner's repair instruction.

Revised on 2026-12-11 to adopt the shared planning and SDLC guidance, document the existing bot workflow, make positioning and retain/refactor/retire scope explicit, and add publication recovery, scheduler checkpoint recovery, partition contracts, and executable validation steps. Implementation remains pending.
