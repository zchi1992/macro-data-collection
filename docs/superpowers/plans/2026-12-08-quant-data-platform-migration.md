# quant-data-platform Migration Implementation Plan


> **For agentic workers:** Use Superpowers `executing-plans` or `subagent-driven-development` when implementing the approved plan. Follow the numbered steps in each task. Record completion, partial work, and the next step in `Progress`.

**Goal:** Migrate `macro-data-collection` into the independently usable `quant-data-platform` data platform, responsible for source ingestion, cleaning, standardization, quality control, versioned storage, and release of research datasets.

**Architecture:** Keep source adapters and domain semantics, but replace PostgreSQL as the operational and canonical store with private R2 object storage, Parquet datasets, and JSON manifests. A single GitHub Actions scheduled/manual workflow wakes a config-driven scheduler; data jobs and the project CLI decide what is due, retry or backfill missed work, and publish validated versions. Consumers read R2 directly; the project does not provide a query API.

**Tech Stack:** Python 3.13, uv, Pydantic, PyArrow/Parquet, boto3 S3-compatible R2 API, GitHub Actions, pytest, Ruff, Pyright.

**Spec:** The design is recorded in this file under Global Constraints, Dataset classification and contract admission, and R2 layout and recovery. Update `docs/architecture.md` and `docs/operations.md` as the corresponding behavior is implemented.

## Global Constraints


- Migration scope includes Treasury, NY Fed, FRED, ECB, Coinbase, and manual Wind CSV/Parquet import. Milestone 1 proves contracts, publication, and scheduling with fixtures. Task 4 connects the inputs to that path.
- R2 is private; local configuration and GitHub Actions Secrets contain credentials, never committed files.
- Standard releases use immutable Parquet objects plus immutable release manifests and a per-dataset `latest.json` pointer.
- Only validated files can enter a release. If validation of the assembled release fails, preserve `latest.json`. A valid update from one source may publish alongside a recorded failure from another.
- Keep raw batches and all standard objects referenced by a release; automatic cleanup is limited to abandoned temporary uploads.
- Each dataset contract documents what its source values mean and how missing values are represented.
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

## Purpose / Big Picture


Before migration, the repository is a Python cross-asset collection application with PostgreSQL canonical records, local raw archives, and a database-backed client. Its initial macro-data name understates the existing market-data scope. After migration, it becomes an independent data platform covering collection, cleaning, standardization, quality checks, private R2 storage, and versioned dataset publication. Any downstream application can read its files directly. A contributor can onboard a source by describing one record, mapping source fields, validating a sample, and publishing a release that a reader can pin. The set of published datasets grows as sources are admitted.

The highest priorities are data contracts, recoverable R2 publication, partition layout, and scheduling. The first milestone includes Tasks 1–3 and proves publication and scheduler recovery with fixtures. The second milestone integrates collection and readers in Tasks 4–5. The third migrates historical data in Task 6. Renaming is the final milestone in Task 7, after the data path has been accepted.

## Progress

- [x] (2026-12-11) Revised the seven implementation tasks and their acceptance checks using Superpowers writing-plans and the ExecPlan rules in `coding-agent-configs/.agent/PLANS.md`.
- [x] (2026-12-11) Defined the classification, contract admission criteria, and storage layout in this plan.
- [x] (2026-12-11) Ran the initial checks at `51f3787`. The lockfile, Ruff, Pyright, 19 unit tests and three PostgreSQL 18 integration tests passed.
- [x] (2026-12-11) Milestone 1 fixture acceptance passed. The contract tests preserve the ECB quote, the Treasury curve coordinate and the Coinbase UTC bar. The storage and scheduler tests cover file layout changes, stale writers, interrupted publication and checkpoint repair.
- [x] (2026-12-11) Published the ECB fixture to a disposable HTTP S3 store through the staging workflow's CLI command. Replaying the same clock skipped the checkpointed job. A separately installed wheel read the pinned 2026-07-01 value of 1.1750 USD per EUR.
- [ ] Run the writer probe against the private Cloudflare staging bucket, dispatch the staging fixture workflow, and read the reported key with the staging reader credential (Tasks 2–3).
- [x] (2026-12-11) Milestone 2 fixture acceptance passed. All five API adapters publish sample data through the object store. An authorized synthetic Wind file and an ECB fixture share the scalar contract. Tests read a pinned mixed-source release and verify that a subsequent failed import retains its last successful timestamp.
- [ ] Accept the production feed mappings and authorized Wind export after the owner verifies staging (Tasks 4–5).
- [x] (2026-12-11) Restored a disposable PostgreSQL dump, ran the dry run, wrote its staged copy to a local HTTP S3 service and ran read-only verification. Both runs produced identical reconciliation reports (Task 6).
- [ ] Run the migration against the owner's complete restored database and matching raw archive in private staging. Retain the reconciliation report and get cutover acceptance (Task 6).
- [ ] Complete milestone 4, naming and compatibility (Task 7).

- [x] (2026-12-29 08:30Z) Split the migration code by responsibility, published the data dictionary and exercised seven view definitions over the two v1 file contracts. Replayed archived inputs, verified the installed wheel and repeated the synthetic staging rehearsal.

## Surprises & Discoveries

A backdated import can fail even when the latest source status is successful. The run report now records that specific attempt. Only eligible candidates can affect another source's quality flags. An initially identical capture can become a transition after a late correction, so its receipt keeps the original run and report.

A signed redirect can leak through HTTP client logging before the response hook runs. The provider request context suppresses those URL logs. The raw manifest keeps the original public request parameters.


The previous collector created four legacy versions for two ECB business keys in the dump rehearsal, including a second capture for an unchanged observation. The migration preserves those legacy versions and the raw bytes. In new ingestion, repeated identical source content shares its first availability.

Some legacy FRED requests recorded a provider vintage even when the request did not establish one. The migration checks the archived request parameters and reports ambiguous records for review. Original SQL rows and raw bytes are kept for reconciliation.

The current repository already has `.github/workflows/ci.yml` and `.github/workflows/bot-pull-request.yml`. CI initializes PostgreSQL 18 and runs the full suite. The bot workflow matches the adopted shared template. Migration must account for these installed workflows instead of assuming initial onboarding.

The checked-in ECB fixture identifies USD per EUR, the Treasury fixture identifies a ten-year point, and the Coinbase response encodes the interval as an array of numeric values. These samples need different interpretation even though all three sources are collected daily.

## Decision Log

On 2026-12-29 the owner chose a dataset-only registry. Start from consumer questions and declare the grain using Kimball and Tidy Data principles. Domains maintain identifiers and terms as rows in reference datasets. Existing mappings remain available through the PostgreSQL transition. Retain physical v1 snapshots and give consumers named views with domain-specific measures. Shared calendar calculations stay internal pending admission of a calendar dataset.

The lossless migration archive contains every SQL row, including quarantined versions. Standard files admit only valid and warning rows. Compare archived and eligible counts separately and block promotion on a mismatch with current or historical SQL reads.

Keep the object store general. Its backends enforce atomic creation and ETag matching. The collector and publisher choose which objects are immutable and when identical retries are safe. Only use conditional writes for release pointers and checkpoints.

On 2026-12-11 the implementation used an additive task branch. PostgreSQL, its explicit reader connection and the existing commands remain available during staging. The historical reconciliation and owner cutover gates still determine when these paths can be retired. The repository and distribution retain their current names until Task 7.

On 2026-12-11 the owner selected a single progress checklist. Each task uses numbered test, implementation, verification, and commit steps. Update the four living sections at each milestone so a new contributor can resume from this file.

On 2026-12-11 the owner approved classification before schema design. Record families guide discovery; the grain, business key and time semantics evidenced by a source determine whether a dataset needs a contract. Keep tick trades/quotes and event/state-change feeds on the roadmap. Sector indexes are in scope as examples; theme baskets are excluded. Downstream models and research portfolios do not determine the platform taxonomy.

Retain raw batches and all objects referenced by published releases. Market and fundamental revisions are assumed infrequent, with bounded overlap rather than full-history refreshes. These decisions preserve reproducibility without requiring continuous historical re-collection.

## Outcomes & Retrospective

On 2026-12-29 the revised exporter restored the synthetic PostgreSQL 18 backup and reconciled two business keys, four versions, two raw objects and eight query comparisons against a local S3 emulator. Staging and read-only verification reports matched byte for byte. A second scheduled collection at the same clock skipped the completed task. Outside the checkout the installed wheel read a pinned ECB fixture through `fx_reference_rates` at 1.1750 USD per EUR. The revised checkout passed frozen dependency sync, lock verification, Ruff, Pyright, both repository validators, database upgrade, reference sync and all 160 tests. The 11 deprecation warnings concern Alembic configuration and the legacy SQL client. Live acceptance remains open.

The staging CLI on the disposable S3 service produced one publication followed by one checkpoint skip. A separate consumer environment, outside the checkout, loaded the packaged contracts and read the pinned release. The storage probe verified read-back, rejected an obsolete ETag and deleted only its temporary key. Repeat on private R2 with `uv run python scripts/verify_r2_staging.py EXPECTED_BUCKET`.

The dump rehearsal used the pre-migration collector and two local ECB payloads. PostgreSQL 18 restored all nine tables. Two business keys, four canonical versions, two raw hashes, and eight current, revision and point-in-time comparisons reconciled. The staging writer and read-only verifier produced byte-identical JSON reports. These samples establish the verification procedure. The owner's archive and private staging bucket are still needed to measure coverage of the actual history.

The original pre-cutover checkout passed `uv lock --check`, `uv run ruff check .`, `uv run pyright`, both repository workflow/documentation validators, and all 129 tests with disposable PostgreSQL 18. The final reconciliation checked every current selection and version identity as well as the eight sample queries. The all-key comparison holds one dataset's projected rows in memory; size the rehearsal machine for the restored history.

## Pre-cutover architecture revision


Maintain this plan under `.agent/PLANS.md`. Start in the existing PR worktree at
`b59006c`. Keep the current package names, configuration paths, SQL compatibility
and published v1 file identities through Task 7. Do not switch production writers.

First split `src/asset_data/contracts.py` into versioned metadata, normalization
and validation. Introduce a dataset-only registry and resolve shared fields before
Parquet conversion. Source mappings select the contract version. Keep existing
source identities for migration. New reference datasets own their instrument rows.
Move release models to metadata and catalog operations to release. Verify with
`uv run pytest tests/unit/test_release_catalog.py tests/unit/test_dataset_contracts.py`.

In parallel, separate requests from offline parsers in providers and process,
archive each payload before parsing and replay by its manifest. Move task planning
and recovery into pipeline, extracting calendar math into utils. In the PostgreSQL
exporter reconcile every archived SQL identity, then publish and compare only usable
versions. Exercise collection, schedule and migration tests with a disposable database.

Finally expose named domain views in `src/quant_data_client/` over the two existing
release formats. Show consumers the grain, fields and units in `docs/datasets/`.
Check historical reads, cutoffs, registry snapshots and a clean wheel install. Run
the checks in Concrete execution and validation, push the reviewed commits to
PR #12 and report synthetic versus live coverage. Revert these commits to roll
back the application. Retain all immutable data and follow the guarded pointer
and checkpoint recovery procedure if any rehearsal has advanced a pointer.

## Context, scope, and recovery


Retain the provider adapters in `src/asset_data/adapters/`, canonical identifiers and provider mappings, quality rules, deterministic fixtures, and established collection semantics. Refactor `src/asset_data/orchestration/`, storage, settings, the CLI, and `src/asset_data_client/` around object storage and manifests. Retire PostgreSQL from ordinary runtime and the old cron/launchd entry points only after equivalent behavior, migration reconciliation, and rollback copies are verified. Preserve legacy exports and compatibility wrappers for the documented transition period.

A canonical ID is the project's stable instrument or series identifier; provider-specific symbols map to it through source reference data. R2 is an S3-compatible object store. Parquet is a typed columnar file format. A release manifest lists the immutable files that comprise a complete dataset snapshot. A release must include unchanged partitions as well as newly written ones, so pinned reads remain complete.

## Dataset classification and contract admission


Record the business topic (such as FX, rates, or equity sectors), record family, and update characteristics separately. For each candidate in `docs/source_matrix.md`, capture one row's meaning (its grain), the source and available sample, publication cadence, expected volume/change rate, revision behavior and admission status. Keep the source's existing verification and usage-rights status distinct from contract approval. A topic can span several families; polling daily says little about how many facts change.

| Candidate record family | What one record describes | Example and distinguishing detail |
| --- | --- | --- |
| Master data and terms | An entity or instrument with attributes effective over an interval | A company, its listed security, or a contract with a multiplier and expiry each needs a stable identity. |
| Relationships and membership | A dated link between two identified objects, optionally with a weight | An industry classification or index constituent. Record the classification system, effective period, and whether the input is a complete snapshot or a delta. An incomplete snapshot cannot establish an exit. |
| Scalar observations | A defined measure for one series and observation period | SOFR, an ECB reference rate or an industry index level. Register units, quotation direction, and price versus total-return methodology where applicable. |
| Interval market data | Trading activity for a particular instrument, venue and interval | A Coinbase daily candle has an interval boundary and OHLCV fields. |
| Curves and cross sections | One coordinate within a dated set of comparable measurements | A Treasury par yield point needs a curve identity, observation date and tenor. An absent tenor remains missing. |
| Disclosed facts | A measure reported by an entity for an instant or reporting period | A filing can restate a prior quarter. Retain the reporting period, disclosure availability and version when a source is admitted. |

These are six classification choices, with no quota for how many contracts to implement. Tick trades and quotes, and events and state changes, are future categories. Defer their field definitions, data collection and R2 layouts. A membership's effective interval or the time of a revision can still be recorded on the corresponding fact.

For each admitted dataset, keep one human-maintained contract in Git under `config/contracts/<dataset_id>/v<version>.yaml`. Define the grain, business key (fields identifying one logical fact), field types and nullability, measures and units, dimensions or domain reference data, provenance, and quality rules. Document effective/observation time, external availability, ingestion time, revision identity and deduplication. If publication time is unknown, label first ingestion as the earliest observed availability; never infer a release timestamp from an observation date. Attach source mapping and fixture references, a partition policy and its rationale. Keep the field schema in the contract so it is maintained once.

A hundred industry indexes with equivalent daily point semantics can share a contract and have separate rows in a domain reference dataset. A second provider can reuse that contract with a source mapping after checking index identity, units, calendar, return methodology and revision semantics. Constituent weights introduce a member identity and effective period, so they require a separate admission decision. If an incoming source conflicts with the contract, retain the raw evidence and block standard publication until a mapping correction, compatible extension, new version or separate dataset is reviewed. Adding a nullable attribute can be compatible after testing old files and readers. Changing a unit, key or time meaning requires an explicit compatibility decision. A corrected observation creates a data revision under the existing contract when its definition is unchanged.

Use [SDMX structure examples](https://github.com/sdmx-twg/sdmx-ml) to identify dimensions and measures, [Open Data Contract Standard](https://github.com/bitol-io/open-data-contract-standard) for the contract and quality template, and [Iceberg snapshots and manifests](https://github.com/apache/iceberg/blob/main/format/spec.md) for publication semantics. These are design references. The runtime uses the project's YAML contracts, PyArrow and R2.

## Enable and verify Cloudflare R2


The account owner performs this setup before the first live storage check in Task 2. Unit tests use fixtures and a local S3-compatible store. Use a private Standard bucket for staging first. Repeat these steps with a separate production bucket and credentials at cutover.

1. Sign in to the Cloudflare dashboard, select the account that will own the data, and open **Storage & databases → R2 Object Storage → Overview** (or search for **R2**). For a new subscription, complete the R2 activation and billing prompts, including a payment method if requested. Confirm the account shows the bucket creation screen. Standard includes a monthly allowance and charges for excess storage and requests. Review [R2 pricing](https://developers.cloudflare.com/r2/pricing/) before enabling collection.
2. Select **Create bucket**, choose **Standard** as the default storage class, and create a staging bucket, for example `quant-data-staging`. Leave public access disabled, including the public development URL. Record the exact bucket name and the S3 API endpoint shown for that account and jurisdiction. For default jurisdiction it is `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`. The bucket name is a separate setting. See [Cloudflare's S3 quickstart](https://developers.cloudflare.com/r2/get-started/s3/).
3. Under **R2 Overview → Account Details → API Tokens → Manage**, create an R2 account API token for the collector with **Object Read & Write**, scoped to the staging bucket. Copy its **Access Key ID** and one-time **Secret Access Key** into a password manager. Issue a separate **Object Read only** token for downstream readers. Create separate writer credentials for local and Actions runs so each can be rotated independently. See [R2 token permissions](https://developers.cloudflare.com/r2/api/tokens/).
4. For local development, put the following entries in the repository's ignored `.env`. Replace the placeholders locally. Task 2 adds these settings to the application and placeholder names to `.env.example`. Configure the boto3 S3 client with region `auto`. Task 7 carries these settings to the planned `QUANT_DATA_` prefix.

       ASSET_DATA_R2_ENDPOINT_URL=https://<ACCOUNT_ID>.r2.cloudflarestorage.com
       ASSET_DATA_R2_BUCKET=quant-data-staging
       ASSET_DATA_R2_ACCESS_KEY_ID=<staging-writer-access-key-id>
       ASSET_DATA_R2_SECRET_ACCESS_KEY=<staging-writer-secret-access-key>

5. For the collection workflow, go to the GitHub repository's **Settings → Environments**, create an environment named `r2-staging`, and enter the endpoint and bucket as environment **variables**, and the two credential values as environment **secrets**. Use the four names shown above. In Task 3 the collection job declares `environment: r2-staging` for its staging run and maps the values under its `env:` as follows. Use an equivalent production environment at cutover. The bot PR environment serves a separate purpose.

       ASSET_DATA_R2_ENDPOINT_URL: ${{ vars.ASSET_DATA_R2_ENDPOINT_URL }}
       ASSET_DATA_R2_BUCKET: ${{ vars.ASSET_DATA_R2_BUCKET }}
       ASSET_DATA_R2_ACCESS_KEY_ID: ${{ secrets.ASSET_DATA_R2_ACCESS_KEY_ID }}
       ASSET_DATA_R2_SECRET_ACCESS_KEY: ${{ secrets.ASSET_DATA_R2_SECRET_ACCESS_KEY }}

From the repository root, run this staging probe with the local writer. Set the final argument to the exact staging bucket name chosen in step 2. It accepts an explicit expected name, compares it with the configured bucket, writes a unique object, verifies its bytes and deletes only that object. It can run before Task 2 adds boto3 to the project.

    uv run --no-project --with boto3 --env-file .env python - quant-data-staging <<'PY'
    import os
    import sys
    from uuid import uuid4

    import boto3

    env = os.environ
    bucket = env["ASSET_DATA_R2_BUCKET"]
    if bucket != sys.argv[1]:
        raise SystemExit("Configured bucket does not match the expected staging bucket")
    s3 = boto3.client(
        "s3", region_name="auto", endpoint_url=env["ASSET_DATA_R2_ENDPOINT_URL"],
        aws_access_key_id=env["ASSET_DATA_R2_ACCESS_KEY_ID"],
        aws_secret_access_key=env["ASSET_DATA_R2_SECRET_ACCESS_KEY"],
    )
    key = f"ops/setup-probes/{uuid4().hex}"
    s3.put_object(Bucket=bucket, Key=key, Body=b"r2-setup-ok")
    try:
        if s3.get_object(Bucket=bucket, Key=key)["Body"].read() != b"r2-setup-ok":
            raise RuntimeError("Staging read-back differs")
    finally:
        s3.delete_object(Bucket=bucket, Key=key)
    print(f"R2 staging read/write/delete OK: {bucket}")
    PY

Expected output is `R2 staging read/write/delete OK: <staging-bucket>`. On access or signature errors, check the account/jurisdiction endpoint, key pair, bucket scope and writer permission. For Task 3 manually dispatch the fixture collection using the staging environment. Confirm its Actions summary names the intended bucket and run-report key, then read the reported object with reader credentials. Record only the result and run link. To rotate a credential, install its replacement, repeat the corresponding check, then revoke the old token.

## R2 layout and recovery


Use four key prefixes. Source payloads and normalized datasets have different identities, and a collection run may contribute to more than one release.

    raw/{source_id}/{source_dataset}/ingest_date=YYYY-MM-DD/{run_id}/{sha256}
    standard/{dataset_id}/schema=vN/{optional_partition_path}/{sha256}.parquet
    catalog/{dataset_id}/releases/{release_id}.json
    catalog/{dataset_id}/latest.json
    ops/runs/{run_id}/report.json
    ops/checkpoints/{job_id}.json

Preserve raw bytes and source metadata by UTC ingestion date. Choose standard partitions per contract from measured volume, expected reads and typical backfills. For example, a January trading bar backfilled in December lands in December's raw prefix and may land in January's year/month standard partition. A small reference dataset can omit the partition path entirely; a sparse observation series may use year only. Record the layout and file bounds in the manifest. A layout change does not by itself change a logical contract. Readers use the manifest for their selected release, including historical layouts. Keep run reports and mutable checkpoints outside the data catalog.

For example, `catalog/market_bars/latest.json` contains `{"release_id":"run-20261211-001","manifest_key":"catalog/market_bars/releases/run-20261211-001.json","schema_version":1}`. Readers resolve that immutable manifest once per request. Publish a complete manifest only after verifying referenced file hashes and schemas. Serialize all publishers, including manual CLI writers, using a tested lock or compare-and-swap mechanism. Prove the chosen mechanism against the configured S3-compatible backend before enabling concurrent writers. GitHub workflow concurrency alone does not serialize local processes.

On retry, reuse stable task keys and compare payload hashes. Leave the prior pointer active on failure. Recovery selects a previously verified manifest and updates the pointer under the same publication guard. Keep PostgreSQL dumps and raw archives until the owner accepts reconciliation; restore the prior runtime configuration and resume the old collector if cutover fails.

## Concrete execution and validation


Run commands from the repository root. Install with `uv sync --frozen`, then establish a baseline with `uv lock --check`, `uv run ruff check .`, `uv run pyright`, and `uv run pytest -m "not integration"`. For database checks, run `docker compose up -d postgres`, `uv run asset-data db upgrade`, `uv run asset-data registry sync`, and `uv run pytest -m integration` with a disposable database configuration. Each command must exit successfully; record actual counts rather than assumed totals.

Tasks below name the implementation files and focused tests. Before Task 7 renames entry points, expose scheduler commands under `asset-data`; introduce `quant-data` with the rename and compatibility wrappers. Scheduler persistence in R2 must store task attempts, next eligible retry, and the last published checkpoint. Persist per-run reports in R2 and expose summaries and sanitized logs in Actions. When publication succeeds but checkpoint persistence fails, recovery must detect the existing release by task key before retrying publication.

Create new task branches with the `agent/` prefix. Follow `AGENTS.md` for the applicable shared guidance. After each task branch passes its checks, push it and dispatch `bot-pull-request.yml` from `main` using the command in `.agent/shared/docs/GITHUB_ACTIONS.md`. Verify the resulting PR author and Actions results. The owner reviews and merges each accepted milestone. Update the workflow inventory when adding collection scheduling or changing CI. Keep the PostgreSQL integration job until legacy migration coverage has a replacement; document the final split of object-store and legacy database checks in Task 6.

### Task 1: Classify and admit datasets using source samples


**Files:** Create `config/contracts/template.yaml`, `src/asset_data/contracts.py` and `tests/unit/test_dataset_contracts.py`. Update `docs/source_matrix.md`, `docs/architecture.md`, `docs/database_schema.md` and the migration mappings in `config/instruments.yaml`. Add versioned contract files only for datasets justified by the admission steps below. Use the existing source fixtures under `tests/fixtures/`.

**Interfaces:** In `src/asset_data/contracts.py`, expose `load_contract(dataset_id: str, version: int) -> DatasetContract` and `validate_record(contract: DatasetContract, record: Mapping[str, object]) -> None`. Raise `ValueError` for invalid standardized records. Adapters retain their source-specific parsers. The writer consumes the approved contract, including field types and partition policy; the reader resolves the contract version recorded in the manifest.

1. Write `test_ecb_mapping_preserves_quote_direction` using `tests/fixtures/ecb_exr.csv`. For 2026-07-01 require the value 1.1750 USD per EUR. Reject an inverted unit paired with the unchanged value. Run `uv run pytest -q tests/unit/test_dataset_contracts.py::test_ecb_mapping_preserves_quote_direction` and observe failure before adding the contract loader.
2. Classify existing Treasury, NY Fed, FRED, ECB and Coinbase feeds from the source matrix and fixtures. Document the candidate families for future sources. For an authorized Wind file, admit its actual contents through the same process in Task 4. Record an open entry when a sample, definition or usage right is missing.
3. Write the reusable contract template, implement loading and validation, and document onboarding in this order: identify the grain and business key, inspect representative source bytes and timestamps, compare with admitted contracts, update reference data or map the source where possible, then validate and approve any necessary contract. Mark the template as an example outside the published dataset registry.
4. Exercise three sample-driven decisions. For ECB, map the series key and units separately from daily values. For Treasury, preserve the 10-year coordinate and 4.25 percent value in `tests/fixtures/treasury_yield_curve.xml`; prove an absent tenor is not zero. Document how the curve and tenor remain recoverable if stored in a shared observation contract. For Coinbase, verify the first candle in `tests/fixtures/coinbase_candles.json` has open 102, close 108 and volume 1234.5, and maps to a venue and UTC interval. When admitting an equity price source, test its contract with a representative sample: preserve each supplied price series and its adjustment basis, and leave an unavailable adjusted series missing in v1.
5. Add cases for a second compatible series reusing a contract, conflicting unit/time semantics blocking publication, identical input producing no new fact and a corrected value retaining its previous version. Verify each admitted contract against its fixture and record the rationale for reuse or separation in the matrix. Leave future families at classification level until evidence supports a contract.
6. Run `uv run pytest -q tests/unit/test_dataset_contracts.py tests/unit/test_domain.py tests/unit/test_adapters.py`. Expect all fixture values, units and temporal checks to pass.
7. Commit as `feat: classify and validate source-backed dataset contracts`.

### Task 2: Implement R2 raw storage, Parquet partitions, and release catalog


**Files:**
- Create: `src/asset_data/storage/object_store.py` (reads, digest checks and atomic writes)
- Create: `src/asset_data/storage/writes.py` (immutable retries and conditional updates)
- Create: `src/asset_data/storage/parquet.py`
- Create: `src/asset_data/storage/catalog.py`
- Modify: `src/asset_data/settings.py`, `.env.example`, `pyproject.toml`, `uv.lock`
- Test: `tests/unit/test_object_store.py`, `tests/unit/test_release_catalog.py`, `tests/unit/test_parquet_layout.py`

**Interfaces:**
- `ObjectStore.get(key: str) -> StoredObject` returns verified bytes and metadata from the same read.
- `ObjectStore.put(key: str, body: bytes, *, metadata: Mapping[str, str] | None = None) -> ObjectMetadata` creates or overwrites an object.
- `ObjectStore.put_if_absent(key: str, body: bytes, *, metadata: Mapping[str, str] | None = None) -> ObjectMetadata` raises `WriteConflict` if the key already exists.
- `ObjectStore.replace(key: str, body: bytes, *, expected_etag: str, metadata: Mapping[str, str] | None = None) -> ObjectMetadata` raises `WriteConflict` if the key is missing or its ETag differs.
- `ObjectMetadata` contains the key, the opaque `etag` and metadata including the computed SHA-256 digest. `StoredObject` adds the object body.
- `ReleaseCatalog.publish(dataset_id: str, release: DatasetRelease) -> None`
- `ReleaseCatalog.resolve(dataset_id: str, release_id: str | None = None) -> DatasetRelease`
- `DatasetRelease` lists immutable file keys, SHA-256, row count, date bounds, contract ID and version, file partition values and layout, source runs, quality report, and per-source outcomes/freshness.

1. Write `tests/unit/test_release_catalog.py::test_failed_publish_preserves_previous_release`. Publish a known release, upload its successor's files and manifest, then inject a failure immediately before the latest pointer update. The decisive assertion is `assert catalog.resolve('market_bars') == previous`.
2. Run `uv run pytest -q tests/unit/test_release_catalog.py::test_failed_publish_preserves_previous_release`. Expect a failure on the missing behavior or interface.
3. Test all four operations on both backends. Verify that `write_immutable` accepts identical retries, rejects changed bytes and never overwrites an existing object. Check that reads detect a digest mismatch.
4. Drive the Parquet writer from the admitted contract. Test an unpartitioned small dataset and a year/month policy for bars. Backfill an earlier observation and verify its raw and standard keys use ingestion and trading dates respectively. Repartition a later release and read both old and new releases by manifest.
5. Test manifest-first publication: upload files and manifest, validate them, then update `latest.json`; injected failure before pointer update leaves the previous release resolvable.
6. Add PyArrow and boto3, implement the settings listed in “Enable and verify Cloudflare R2”, and keep unit tests on a local S3-compatible backend. Record the live staging probe result separately from fixture results before connecting the collector.
7. Implement conditional pointer updates against the previously observed object version. Have two writers start from the same release. Only one may advance the pointer. The losing writer must reload the new manifest and preserve its unchanged partitions before retrying.
8. Run `uv run pytest tests/unit/test_object_store.py tests/unit/test_release_catalog.py tests/unit/test_parquet_layout.py`; all pass.
9. Commit as `feat: add R2 parquet release storage`.

### Task 3: Build config-driven scheduling and GitHub Actions runner


**Files:**
- Create: `src/asset_data/orchestration/planner.py`
- Create: `src/asset_data/orchestration/state.py`
- Modify: `config/schedules.yaml`, `.agent/shared/docs/GITHUB_ACTIONS.md`
- Create: `.github/workflows/collect-data.yml`
- Modify: `src/asset_data/orchestration/schedule.py`, `src/asset_data/cli/app.py`, `scripts/cron.example`, `scripts/com.crossasset.collect.plist`
- Test: `tests/unit/test_schedule_planner.py`, `tests/unit/test_schedule_state.py`, `tests/unit/test_cli.py`

**Interfaces:**
- `plan_due_jobs(now: datetime, schedules: Sequence[DatasetSchedule], state: ScheduleState) -> SchedulePlan`
- `SchedulePlan` contains due, waiting, skipped, and retry jobs with a reason and stable task key.
- Stable task key: `provider_id/dataset_id/instrument_id/target_period`; checkpoint advances only after the corresponding data release is published.

1. Write `tests/unit/test_schedule_state.py::test_published_job_recovers_checkpoint`. Use a fixed clock. Fail the checkpoint write after publication, then run the same due job again using persisted state. The decisive assertion is `assert recovered.checkpoint == target_period and publish_count == 1`.
2. Run `uv run pytest -q tests/unit/test_schedule_state.py::test_published_job_recovers_checkpoint`. Expect a failure on the missing behavior or interface.
3. Test DST transitions, exchange holidays, not-yet-published data, missed hourly invocations, retry deadline, and duplicate invocation with a fixed clock.
4. Support schedule configuration for timezone, calendar, earliest check, polling interval, retry delays, deadline, bounded lookback, and release window.
5. Add `asset-data schedule preview --now <ISO-8601>` to show due/waiting/skipped/retry jobs and reasons without network or storage writes. Task 7 introduces the `quant-data` entry point.
6. Add GitHub Actions hourly UTC wakeup and `workflow_dispatch`; workflow calls the project scheduler, uses GitHub Secrets for R2/provider credentials, limits job duration, and uses concurrency to prevent simultaneous publishers.
7. Preserve existing market/crypto behavior as explicit schedule entries; move provider release timing into config rather than workflow YAML.
8. Add `asset-data schedule run --now <ISO-8601>` to execute eligible jobs. Store attempts, next retry, checkpoints and reports in R2. In Actions, show counts by status and the R2 report key in the run summary. Prove the workflow first with fixture jobs before connecting live sources in Task 4.
9. Run `uv run pytest tests/unit/test_schedule_planner.py tests/unit/test_schedule_state.py tests/unit/test_cli.py`; all pass.
10. Commit as `feat: schedule dataset collection jobs`.

### Task 4: Refactor ETL and add manual Wind file ingestion


**Files:**
- Create: `src/asset_data/ingestion/file_import.py`
- Create: `config/import_mappings/wind.yaml`
- Modify: `src/asset_data/orchestration/service.py`, `src/asset_data/adapters/base.py`, `src/asset_data/quality/engine.py`, `src/asset_data/cli/app.py`
- Test: `tests/unit/test_file_import.py`, `tests/unit/test_collection_service.py`, `tests/unit/test_quality.py`

**Interfaces:**
- `import_file(path: Path, mapping: ImportMapping, run_id: str) -> RawDatasetBatch`
- Pipeline stages use Task 1 domain records, Task 2 object store/catalog, and Task 3 job/run IDs.
- Each job outcome records source, dataset, target period, status, counts, error class/message, raw object key, and freshness.

1. Write `tests/unit/test_file_import.py::test_partial_import_records_failed_source`. Supply a valid API batch and a malformed Wind file for the same dataset. Also assert that only the valid update appears and the Wind entry retains its previous success timestamp. The decisive assertion is `assert release.outcomes['wind'].status == 'failed'`.
2. Run `uv run pytest -q tests/unit/test_file_import.py::test_partial_import_records_failed_source`. Expect a failure on the missing behavior or interface.
3. Test local Wind sample import and ensure a repeated import is idempotent.
4. Persist every HTTP response and uploaded local file to immutable raw storage before parsing; capture request/export metadata, fetched time, content type, hash, parser and mapping versions.
5. Record the Task 1 admission decision for each provider feed or Wind mapping before standard publication. Validate mapped records against the approved contract version. Map CSV/Parquet columns explicitly to canonical fields; reject unknown IDs, invalid dates/timezones, incompatible units, and unmapped required fields; preserve nulls instead of substituting data.
6. Apply schema and quality rules, deduplicate on dataset business keys, skip identical content hashes, and retain changed records as new versions.
7. Allow a dataset release with successful and failed sources when at least one valid update exists; mark missing ranges and last-success timestamps in the release manifest. Validation failure for a file blocks that file from the release.
8. Run `uv run pytest tests/unit/test_file_import.py tests/unit/test_collection_service.py tests/unit/test_quality.py`; all pass.
9. Commit as `feat: standardize API and local file ingestion`.

### Task 5: Replace database reader with direct R2 dataset client


**Files:**
- Create: `src/quant_data_client/__init__.py`, `src/quant_data_client/client.py`
- Modify: `src/asset_data_client/client.py`, `src/asset_data_client/__init__.py`, `src/asset_data/storage/__init__.py`
- Test: `tests/unit/test_dataset_client.py`, `tests/unit/test_client_compat.py`

**Interfaces:**
- `QuantDataClient(store: ObjectStore, *, release_id: str | None = None)` implements the existing client method signatures, including `get_series_history(instrument_ids, start, end, vintage=None)`. Its catalog resolves latest or fixed releases and reads only requested Parquet partitions.
- Keep existing history, latest, freshness, revision, and instrument-list methods with DataFrame results during the compatibility period; do not require a running API server.
- Client accepts R2 settings or an injected object-store implementation for tests.

1. Write `tests/unit/test_dataset_client.py::test_snapshot_visible_only_after_ingestion`. Use an ingestion-only observation with value 12 and no official vintage. Set availability to midnight UTC. Query the same pinned release using the previous UTC date and the ingestion date as vintage cutoffs. The decisive assertion is `assert before.empty and after['value'].tolist() == [12]`.
2. Run `uv run pytest -q tests/unit/test_dataset_client.py::test_snapshot_visible_only_after_ingestion`. Expect a failure on the missing behavior or interface.
3. Test latest and fixed-release reads, projection/date filtering, quality filtering, freshness, and version metadata.
4. Test vintage queries enforcing `available_at <= cutoff`; ingestion snapshots are unavailable before their first ingestion time.
5. Implement the client by resolving the release once, pruning listed files by their manifest bounds across partition layouts and applying availability and quality filters before selecting the requested versions. Preserve the legacy DataFrame column names and ordering.
6. Keep `AssetDataClient` import compatibility by forwarding to `QuantDataClient` and emitting a deprecation warning.
7. Run `uv run pytest tests/unit/test_dataset_client.py tests/unit/test_client_compat.py`; all pass.
8. Commit as `feat: read versioned parquet datasets`.

### Task 6: Migrate PostgreSQL and raw archive data


**Files:**
- Create: `scripts/migrate_postgres_to_r2.py`
- Create: `tests/migration/test_postgres_export.py`, `tests/migration/test_migration_reconciliation.py`
- Modify: `docs/operations.md`, `docs/downstream_access.md`, `docker-compose.yml`, `.github/workflows/ci.yml`, `pyproject.toml`
- Test: `tests/migration/test_postgres_export.py`, `tests/migration/test_migration_reconciliation.py`

**Interfaces:**
- `uv run python scripts/migrate_postgres_to_r2.py --dry-run --raw-root PATH --staging-prefix PREFIX` reads the legacy URL from the environment and reports discrepancies. Omit `--dry-run` to write and verify staged objects. The migration tool reads a PostgreSQL source (restore a dump into a disposable database first) and local raw root, writes only to a specified staging R2 prefix, emits a reconciliation report, and never changes production `latest.json`.
- Report includes table counts, unique business keys, versions, raw-object counts/digests, missing references, and sampled query comparisons.

1. Write `tests/migration/test_migration_reconciliation.py::test_missing_raw_object_blocks_cutover`. Remove one referenced raw object from a disposable export. Require a nonzero verification exit and an unchanged production pointer. The decisive assertion is `assert report.missing_references == [missing_key]`.
2. Run `uv run pytest -q tests/migration/test_migration_reconciliation.py::test_missing_raw_object_blocks_cutover`. Expect a failure on the missing behavior or interface.
3. Archive the source reference tables, all canonical record versions, runs/items, quality issues, payload manifests and each referenced raw object. Reconcile every row in the archive and only publish eligible versions to standard datasets.
4. Add an explicit cutover runbook: pause writes, export final delta, reconcile again, change runtime configuration, run one scheduled collection and one fixed-release read; retain old PostgreSQL and raw files as rollback copies.
5. Remove PostgreSQL from normal runtime, CI services, Docker startup, and required runtime dependencies only after the migration command has an isolated legacy dependency group.
6. Run `uv run pytest tests/migration`; migration tests pass against a disposable PostgreSQL fixture.
7. Run dry-run and staging migration; reconcile counts, hashes, current-source selection, revisions and representative point-in-time queries.
8. Commit as `feat: migrate canonical history to R2`.

### Task 7: Rename project after data path is accepted


**Files:**
- Modify: `pyproject.toml`, `src/asset_data/`, `src/asset_data_client/`, `src/quant_data_client/`, `.env.example`, `README.md`, `docs/`, `scripts/`, `.github/workflows/ci.yml`
- Test: `tests/unit/test_legacy_entrypoints.py`, full unit suite

**Interfaces:**
- Consumers use `quant-data` and `qdp_client.QuantDataClient`. During the transition the old CLI forwards the same arguments and exit status, and old module imports keep working for one release.

1. Write `tests/unit/test_legacy_entrypoints.py::test_legacy_cli_exposes_schedule_preview`. Run asset-data and quant-data with identical schedule preview arguments, fixed time and fixture state. Require exit code zero and capture the legacy deprecation notice separately on stderr. The decisive assertion is `assert legacy.stdout == current.stdout`.
2. Run `uv run pytest -q tests/unit/test_legacy_entrypoints.py::test_legacy_cli_exposes_schedule_preview`. Expect a failure on the missing behavior or interface.
3. Rename distribution to `quant-data-platform`, primary Python package to `qdp`, CLI to `quant-data`, client package to `qdp_client`, and environment prefix to `QUANT_DATA_`.
4. Retain `asset_data`, `asset_data_client`, `quant_data_client` and `asset-data` compatibility wrappers for one release with deprecation warnings.
5. Update README, architecture, operations, source matrix, scripts, Docker labels/service names, and CI references. Document Actions setup: add repository Secrets, enable workflow, run manually from Actions, inspect run steps/logs, and retrieve durable run/quality reports from R2.
6. Remove obsolete PostgreSQL setup instructions from the normal quick start; keep migration-only instructions.
7. Run `uv run pytest -q tests/unit/test_legacy_entrypoints.py` and require both CLI names to produce the same preview.
8. After accepting the compatibility checks and agreeing a cutover window with the owner, rename the GitHub repository to `quant-data-platform`. Update the remote URL and verify a fresh clone, bot workflow dispatch and a manual collection against the renamed repository. Revert the remote rename and URLs if these checks fail.
9. Run `uv lock --check`, `uv run ruff check .`, `uv run pyright`, and `uv run pytest -m "not integration"`; all pass.
10. Commit as `refactor: rename project to quant-data-platform`.

## Milestone Acceptance


Milestone 1 must demonstrate onboarding from the classification matrix through a validated contract to a pinned Parquet release. Show which sample reused a mapping and which required additional dimensions or a separate contract, with the values from Task 1. Read the release after a layout change. Milestone 1 ends when the fixture publication survives an interrupted pointer update and replay of a published job repairs its checkpoint. Run the focused suites in Tasks 1–3. Milestone 2 ends when a Wind fixture and a provider fixture produce a release that Task 5 can read by ID, including its freshness status. Run the suites in Tasks 4–5. For milestone 3, run Task 6 against the staging copy and retain the reconciliation report. For milestone 4, run both CLI names against the same fixture before the repository rename.

The migration is accepted when all existing sources collect and publish through R2; a Wind sample file enters the same ETL path; latest and pinned releases are directly readable; schedule preview and GitHub Actions scheduled/manual runs work; late/missed jobs are retried from R2 state; partial success is visible; release failures never move the latest pointer; migrated history reconciles with PostgreSQL; ordinary runtime and downstream reading require no PostgreSQL; and legacy names work with deprecation warnings during the compatibility window.

## Revision note


Updated Task 2 to separate the four object store operations from retry and publication policies. Both the in-memory backend and the local S3 emulator passed the same conditional write tests.

Implemented the pre-cutover paths on the migration branch and recorded the fixture, dump-restore and installed-client evidence. GitHub listed only the bot pull request environment during this rehearsal. The staging workflow and production naming milestones require owner-side setup and acceptance.

Added R2 subscription, private staging bucket setup, scoped writer and reader credentials, GitHub Actions environment wiring and a disposable staging probe on 2026-12-11. These instructions define the operator handoff for Tasks 2 and 3. Live provisioning and verification remain pending.


Revised on 2026-12-11 to replace the fixed five-schema inventory with a six-family classification, evidence-based contract admission and dataset-specific R2 layouts. The scheduled publication and direct-reader tasks now share these semantics. The two future families have roadmap scope only.

Previously revised on 2026-12-11 to combine the Superpowers task format with the owner's selected ExecPlan tracking rule. Each task identifies a failing test, the behavior that makes it pass, and a verification command. Current milestone status is recorded in Progress.

Revised on 2026-12-29 to align the pre-cutover modules, domain views and migration eligibility with the owner's architecture. Package and directory renames remain in Task 7.
