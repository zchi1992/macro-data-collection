# quant-data-platform Migration Implementation Plan


> **For agentic workers:** Use Superpowers `executing-plans` or `subagent-driven-development` when implementing the approved plan. Follow the numbered steps in each task. Record completion, partial work, and the next step in `Progress`.

Migrate `macro-data-collection` to private R2 storage with immutable Parquet
releases and a read-only Python client. Keep the existing PostgreSQL collector
available until both historical recovery and ongoing collection have been
verified. The owner decides when to switch consumers and retire the old system.

Use Python 3.13, uv, Pydantic, PyArrow, boto3, GitHub Actions, pytest, Ruff and
Pyright. Follow the [architecture](../../architecture.md) for module boundaries
and the [operations guide](../../operations.md) for the current commands.

## Global Constraints

### First edition scope (supersedes the broader staging rehearsal below)

PR #12 has two independent standard datasets. `us_treasury_par_yield_curve`
currently collects 3M, 2Y, 5Y, 10Y and 30Y points from Treasury.
`us_overnight_rates` collects SOFR from the New York Fed and FRED. Other
assets remain on the legacy path. The earlier generic releases and seven
views below are historical rehearsal evidence.

**Next step.** Fix the archive inventory in Task 6 before relying on any
migration result. The current exporter can report success while omitting
eight tables. The active feeds now use [dataset mappings](../../../config/mappings/rates.yaml).
Compare the additional FRED pairs and 20Y proposal separately in Tasks 4 and 5
before expanding the schedule. Reconcile the two datasets and compare ongoing
collection for the remaining feeds.

Use a fresh private staging prefix. Keep the previous prefix, reader, SQL
backup and corresponding raw files available for rollback. Never use the
owner's live database for tests or advance production pointers in a rehearsal.

- R2 is private; local configuration and GitHub Actions Secrets contain credentials, never committed files.
- Standard releases use immutable Parquet objects plus immutable release manifests and a per-dataset `latest.json` pointer.
- Only validated files can enter a release. If validation of the assembled release fails, preserve `latest.json`. A valid update from one source may publish alongside a recorded failure from another.
- Keep raw batches and all standard objects referenced by a release; automatic cleanup is limited to abandoned temporary uploads.
- The dataset dictionary documents what source values mean and how missing values are represented.
- Assume market and fundamental history revisions are infrequent: do not schedule full-history refreshes; use bounded overlap for gap detection and publish changed records as new versions. Low-frequency revisable macro series use configured bounded lookback.
- Wind upload is manual and subject to data-use authorization; do not put Wind credentials or exports in GitHub.
- Downstream consumers read files/manifests directly. Do not build a query API or application-specific exporter in this migration.

## Review Focus


- Can a clean restore recover every table, value, version and file, including
  quarantined rows and data outside the two published datasets?
- Can a reader trace a rate to its provider, resource, code or column and raw
  capture, then reproduce the same selection at an earlier cutoff?
- Does a failed source retain its last successful time while other updates publish?
- Can a stale writer, interrupted upload or retry lose data or advance a checkpoint
  twice? Exercise DST, holidays, delayed releases and bounded catch-up.

## Purpose / Big Picture


Before migration, the repository is a Python cross-asset collection application with PostgreSQL canonical records, local raw archives, and a database-backed client. Its initial macro-data name understates the existing market-data scope. After migration, it becomes an independent data platform covering collection, cleaning, standardization, quality checks, private R2 storage, and versioned dataset publication. Any downstream application can read its files directly. A contributor can onboard a source by describing one record, mapping source fields, validating a sample, and publishing a release that a reader can pin. The set of published datasets grows as sources are admitted.

Track three different outcomes. An archive preserves what was collected.
A standard release makes an admitted dataset queryable. Replacing a collector
also requires evidence that future observations and revisions will keep
arriving. A successful rates pilot establishes only the second outcome for
those two datasets.

## Progress

- [x] (2027-01-02) Grouped R2 commands in one module. Verified the manual
  command name, schedule preview and checkpoint isolation.

- [x] (2027-01-02) Moved R2 acceptance into the operations runbook. Verified
  shared CLI behavior, missing credentials and isolated sample replay.

- [x] (2027-01-01) Separated PostgreSQL commands, production scheduling and
  sample verification. Checked CLI compatibility, replay and report keys.

- [x] (2027-01-01) Derived schema identity from resolved fields, removed manual
  YAML versions and verified short-ID collisions, old releases and migration.

- [x] (2026-12-31) Task 1 mapping work. Replaced `config/instruments.yaml` with grouped
  rates mappings. Pinned source columns, input units, rate selectors and priorities
  for replay. Generated field origins from these mappings and isolated
  the old SQL collector's seed from current feed admission.
- [x] (2026-12-31) Published both rates definitions as v2 in fixtures. Verified
  the two original v1 fixture releases remain readable by release ID.
- [x] (2026-12-31) Compared the supplied `98f70b9` collector snapshot and
  two-table inventory with PR #12 at `eaaf81b`. Reproduced the archive omission
  on a disposable database. Recorded the mapping design and acceptance checks.
- [ ] Task 6 steps 1–4. Detect schema differences, archive the complete source
  and prove restoration using both legacy schema versions.
- [ ] Tasks 4 and 5. Reconcile the missing FRED pairs and test
  20Y and source priority changes separately.
- [ ] Task 6 steps 5–8. Verify the owner's history, compare continuing feeds,
  rehearse rollback and obtain separate approval for each switch.

Earlier results and outstanding environment checks follow in their original scope.

- [x] (2026-12-31) Grouped US definitions in `config/datasets/rates.yaml` by region
  and moved prose to `docs/datasets/`. All 182 tests passed, including nested
  discovery and duplicate key checks. The installed wheel replayed both v1
  releases from `a03be17` and the generated dictionary was byte-identical.
  Upgrade readers before writing new manifests. No Parquet rewrite is required.

- [x] (2026-12-30) Replaced generic staging datasets with independent Treasury and SOFR releases for PR #12. All 179 tests passed with disposable PostgreSQL 18. Static checks and documentation validators passed. The offline schedule published both datasets and an installed wheel reproduced both releases using the dictionary example. Live collection, private R2 and full owner history remain unverified.

- [x] (2026-12-11) Revised the seven implementation tasks and their acceptance checks using Superpowers writing-plans and the ExecPlan rules in `coding-agent-configs/.agent/PLANS.md`.
- [x] (2026-12-11) Defined the classification, contract admission criteria, and storage layout in this plan.
- [x] (2026-12-11) Ran the initial checks at `51f3787`. The lockfile, Ruff, Pyright, 19 unit tests and three PostgreSQL 18 integration tests passed.
- [x] (2026-12-11) Milestone 1 fixture acceptance passed. The contract tests preserve the ECB quote, the Treasury curve coordinate and the Coinbase UTC bar. The storage and scheduler tests cover file layout changes, stale writers, interrupted publication and checkpoint repair.
- [x] (2026-12-11) Published the ECB fixture to a disposable HTTP S3 store through the staging workflow's CLI command. Replaying the same clock skipped the checkpointed job. A separately installed wheel read the pinned 2026-07-01 value of 1.1750 USD per EUR.
- [ ] Run the writer probe against the private Cloudflare staging bucket, dispatch the staging fixture workflow, and read the reported key with the staging reader credential (Tasks 2–3).
- [x] (2026-12-11) Milestone 2 fixture acceptance passed. All five API adapters publish sample data through the object store. An authorized synthetic Wind file and an ECB fixture share the scalar contract. Tests read a pinned mixed-source release and verify that a subsequent failed import retains its last successful timestamp.
- [ ] Accept the production rates feed mappings after the owner verifies staging (Tasks 4–5).
- [x] (2026-12-11) Restored a disposable PostgreSQL dump, ran the dry run, wrote its staged copy to a local HTTP S3 service and ran read-only verification. Both runs produced identical reconciliation reports (Task 6).
- [ ] Complete milestone 4, naming and compatibility (Task 7).

- [x] (2026-12-29 08:30Z) Split the migration code by responsibility, published the data dictionary and exercised seven view definitions over the two v1 file contracts. Replayed archived inputs, verified the installed wheel and repeated the synthetic staging rehearsal.

## Surprises & Discoveries

Two archived daily rates definitions used calendar descriptions in `frequency`.
Normalizing those two exact labels before hashing allowed compatible new files
to join the old history without modifying the original snapshots.


### Legacy collector review on 2026-12-31


The owner supplied a source snapshot identified by `98f70b9` and aggregate
counts from `canonical.series_observations` and `canonical.market_bars`. The
counts cover **257,586 version rows**, 132 instruments and 141 instrument/provider
pairs across 15 providers. They include repeated captures. They do not measure
distinct revisions or cover all database tables. Recompute them on the restore.

| Coverage at `eaaf81b` | Pairs | Version rows | Action |
| --- | ---: | ---: | --- |
| Scheduled IDs and providers | 7 | 22,126 | Verify codes, dates, units, values, quality and revisions |
| Same five Treasury tenors via FRED | 5 | 14,268 | Add missing source mappings before exporting eligible rows |
| Outside the current pilot | 129 | 221,192 | Archive all rows and track collection coverage separately |

The snapshot defines 175 instruments, 21 providers and 151 mappings. All 132
historical IDs match, but only 140 pairs match. Recover the missing FRED
`MACRO_US_CLI` code and its validity dates from SQL and request evidence
(590 rows). Keep its OECD history separate (261 rows). Ten CFTC TFF mappings
lack a registered collector and `EQ_HK_HSTECH` has no history in the inventory.
A configuration entry alone cannot establish coverage.

**Archive defect.** A disposable PostgreSQL 18 database upgraded with the
snapshot's migrations through `0006` contained 17 business tables.
`_archive_tables` in `scripts/migrate_postgres_to_r2.py` enumerated nine
from the PR's ORM metadata. In a separate TRACE trade example, migration and
`--verify-only` both returned zero and two raw objects survived, yet both
`canonical.bond_trades` rows were absent from the archive. The missing tables
are listed here so the regression test can check even empty ones.

    metadata.bond_instruments
    metadata.ai_basket_memberships
    canonical.bond_trades
    canonical.bond_daily_metrics
    canonical.ai_credit_daily
    canonical.ai_issuance_daily
    canonical.ai_free_credit_pressure_daily
    canonical.sec_debt_filing_candidates

**Reuse evidence.** Of 93 exported files, 38 were added and 27 changed against
`a2e3a23`. Both sides changed 21 files differently. Port tested behavior
selectively. With `openpyxl` installed, 68 legacy tests passed and two
asserted stale registry counts. Check synchronized IDs and mappings against
the loaded inputs and keep explicit examples for important series.

### Earlier rehearsals


A backdated import can fail even when the latest source status is successful. The run report now records that specific attempt. Only eligible candidates can affect another source's quality flags. An initially identical capture can become a transition after a late correction, so its receipt keeps the original run and report.

A signed redirect can leak through HTTP client logging before the response hook runs. The provider request context suppresses those URL logs. The raw manifest keeps the original public request parameters.


The previous collector created four legacy versions for two ECB business keys in the dump rehearsal, including a second capture for an unchanged observation. The migration preserves those legacy versions and the raw bytes. In new ingestion, repeated identical source content shares its first availability.

Some legacy FRED requests recorded a provider vintage even when the request did not establish one. The migration checks the archived request parameters and reports ambiguous records for review. Original SQL rows and raw bytes are kept for reconciliation.

The current repository already has `.github/workflows/ci.yml` and `.github/workflows/bot-pull-request.yml`. CI initializes PostgreSQL 18 and runs the full suite. The bot workflow matches the adopted shared template. Migration must account for these installed workflows instead of assuming initial onboarding.

The checked-in ECB fixture identifies USD per EUR, the Treasury fixture identifies a ten-year point, and the Coinbase response encodes the interval as an array of numeric values. These samples need different interpretation even though all three sources are collected daily.

## Decision Log

Use parallel `manual` and `schedule` CLI groups in `src/asset_data/cli/collection.py`.
Both construct the same R2 collector. Only scheduled jobs advance checkpoints.
Keep the Python ingestion API and legacy PostgreSQL commands unchanged.

A runtime flag cannot verify the bucket or the credentials in use. Keep the
probe and replay in the deployment procedure. Share settings, argument parsing
and exit codes used by R2 commands. Keep SQL-only behavior with the old CLI.

Keep scheduled and manual R2 publication separate from PostgreSQL commands.
Move the simulated provider and clock into verification code. Run the same
scheduler against memory in tests and the isolated staging prefix in Actions.

Use the first eight hexadecimal digits of a dataset's full schema hash in object
keys. Keep the full digest in each new manifest and bind a short ID to one digest
per dataset. This keeps paths short and prevents an ambiguous append. Preserve
the numerical rates format for reading legacy files and source snapshots.


On 2026-12-31 the owner removed `curve_id`, `provider`, `provider_code` and
`unit` from standard output. The dataset identifies the curve. Each measure
declares its own unit. Keep provenance in Parquet file metadata and apply
the pinned source priorities after filtering by historical availability.

On 2026-12-31 the owner chose dataset-centric source mappings. Use `series`
for API codes and `table` for tabular inputs. Apply field mapping and unit
conversion in `process/`. Keep derived measures in `process/derive/`. Reconsider
a separate module if an external scheduler needs to run derivations independently.
The first edition requires no derived dataset. Preserve public v1 identifiers
and historical mappings when retiring `instruments.yaml`.

Treat the legacy schema and collection inventory as migration inputs regardless
of publication scope. The archive must be recoverable before switching readers.
Keep collection running for every outstanding feed until its replacement is
verified or the owner explicitly retires that feed.

The owner narrowed the first edition to US Treasury par yields and overnight funding.
Use `config/datasets/rates.yaml` as the sole source of public field, key and unit
definitions. Mappings select a dataset by ID. The release pins the resolved
definition and its schema hash. Migrate schema or semantic changes and use a new release for observations
and corrections. Keep dataset-specific release IDs and retain the old staging
prefix with its original reader. Test other feeds only for legacy compatibility.

On 2026-12-29 the owner chose a dataset-only registry. Use consumer questions, Kimball and Tidy Data principles to guide dataset design. Domains maintain identifiers and terms as rows in reference datasets. Existing mappings remain available through the PostgreSQL transition. The earlier seven views were superseded by two native definitions on 2026-12-30. Shared calendar calculations stay internal pending admission of a calendar dataset.

The lossless migration archive contains every SQL row, including quarantined versions. Standard files admit only valid and warning rows. Compare archived and eligible counts separately and block promotion on a mismatch with current or historical SQL reads.

Keep the object store general. Its backends enforce atomic creation and ETag matching. The collector and publisher choose which objects are immutable and when identical retries are safe. Only use conditional writes for release pointers and checkpoints.

On 2026-12-11 the implementation used an additive task branch. PostgreSQL, its explicit reader connection and the existing commands remain available during staging. The historical reconciliation and owner cutover gates still determine when these paths can be retired. The repository and distribution retain their current names until Task 7.

On 2026-12-11 the owner selected a single progress checklist. Each task uses numbered test, implementation, verification, and commit steps. Update the four living sections at each milestone so a new contributor can resume from this file.

On 2026-12-11 the owner approved classification before schema design. Record families guide discovery; the business key and time semantics evidenced by a source determine whether a dataset needs a contract. Keep tick trades/quotes and event/state-change feeds on the roadmap. Sector indexes are in scope as examples; theme baskets are excluded. Downstream models and research portfolios do not determine the platform taxonomy.

Retain raw batches and all objects referenced by published releases. Market and fundamental revisions are assumed infrequent, with bounded overlap rather than full-history refreshes. These decisions preserve reproducibility without requiring continuous historical re-collection.

## Outcomes & Retrospective

The built wheel exposes `manual collect` and `schedule` from one module.
A manual Treasury sample published all five tenors without creating a
checkpoint. The fixed-time preview still listed all three scheduled streams.

On 2027-01-02 the local S3 emulator rejected a stale writer and the probe
removed its test key. The workflow shell steps published two targets, then
skipped both on replay. A second client read both reports and matched the
run IDs and counts. Private R2 permissions still need deployment verification.

The staging workflow's shell steps published two sample datasets on a local
S3 emulator. A repeat skipped both targets. All 23 objects, including both
reports, stayed under `fixtures/schedule/`. No live providers or private buckets
were used. The CLI rejects sample flags before opening a store.

On 2027-01-01 all 218 tests passed with a fresh PostgreSQL 18 database.
Both saved v2 fixtures supported a pinned read, rollback and append under
the new schema IDs. Live R2 verification remains separate.

The installed wheel loaded all seven active mappings independently of the
legacy SQL seed. It replayed the saved 10Y and SOFR captures (4.25% and 3.68%),
read both v1 releases by ID and published both v2 fixtures. The legacy loader
retains 58 instruments and 16 mappings for the original SQL collector. During
migration the restored database supplies the actual rows and priorities.

The nine-table rehearsals below establish recovery only for their fixtures.
The `0006` reproduction invalidates any claim of complete archive coverage on
the newer collector. No owner rows or matching raw files have been restored.
Private R2, live collection parity and production acceptance remain open.

On 2026-12-29 the revised exporter restored the synthetic PostgreSQL 18 backup and reconciled two business keys, four versions, two raw objects and eight query comparisons against a local S3 emulator. Staging and read-only verification reports matched byte for byte. A second scheduled collection at the same clock skipped the completed task. Outside the checkout the installed wheel read a pinned ECB fixture through `fx_reference_rates` at 1.1750 USD per EUR. The revised checkout passed frozen dependency sync, lock verification, Ruff, Pyright, both repository validators, database upgrade, reference sync and all 160 tests. The 11 deprecation warnings concern Alembic configuration and the legacy SQL client. Live acceptance remains open.

The staging CLI on the disposable S3 service produced one publication followed by one checkpoint skip. A separate consumer environment, outside the checkout, loaded the packaged contracts and read the pinned release. The storage probe verified read-back, rejected an obsolete ETag and deleted only its temporary key. Repeat on private R2 with `uv run python scripts/verify_r2_staging.py EXPECTED_BUCKET`.

The dump rehearsal used the pre-migration collector and two local ECB payloads. PostgreSQL 18 restored all nine tables. Two business keys, four canonical versions, two raw hashes, and eight current, revision and point-in-time comparisons reconciled. The staging writer and read-only verifier produced byte-identical JSON reports. These samples establish the verification procedure. The owner's archive and private staging bucket are still needed to measure coverage of the actual history.

The original pre-cutover checkout passed `uv lock --check`, `uv run ruff check .`, `uv run pyright`, both repository workflow/documentation validators, and all 129 tests with disposable PostgreSQL 18. The final reconciliation checked every current selection and version identity as well as the eight sample queries. The all-key comparison holds one dataset's projected rows in memory; size the rehearsal machine for the restored history.

## Pre-cutover architecture revision


Keep the PR #12 worktree, current packages and `asset-data` CLI. The target
[code map](../../architecture.md#code-map) describes responsibilities first.
Defer the directory migration and package renames to Task 7. Retain the
PostgreSQL reader for legacy consumers until their queries are covered.

A dataset definition specifies the public fields, key and units. Its hash
identifies the resolved schema. A release ID identifies an immutable
snapshot of one dataset. Resolve every release using its own definition and
source references, including the older `catalog/registry/` snapshots.

## Context, scope, and recovery


R2 is an S3-compatible object store. A release manifest lists every Parquet
file in a complete snapshot, including unchanged partitions. A provider's
resource identifies the input independently of any output dataset. Preserve
legacy instrument IDs, provider codes, effective dates and source precedence
so historical selections can be replayed.

Keep database backups, original files and old launch schedules until Task 6
passes. Roll back application changes by reverting the affected commits.
Restore compatible pointers and checkpoints together using the
[recovery procedure](../../operations.md#owner-cutover-and-rollback).

## Dataset classification and contract admission


Record the business topic (such as FX, rates, or equity sectors), record family, and update characteristics separately. For each candidate in `docs/source_matrix.md`, capture the source and available sample, publication cadence, expected volume/change rate, revision behavior and admission status. Keep the source's existing verification and usage-rights status distinct from contract approval. A topic can span several families; polling daily says little about how many facts change.

| Candidate record family | What one record describes | Example and distinguishing detail |
| --- | --- | --- |
| Master data and terms | An entity or instrument with attributes effective over an interval | A company, its listed security, or a contract with a multiplier and expiry each needs a stable identity. |
| Relationships and membership | A dated link between two identified objects, optionally with a weight | An industry classification or index constituent. Record the classification system, effective period, and whether the input is a complete snapshot or a delta. An incomplete snapshot cannot establish an exit. |
| Scalar observations | A defined measure for one series and observation period | SOFR, an ECB reference rate or an industry index level. Register units, quotation direction, and price versus total-return methodology where applicable. |
| Interval market data | Trading activity for a particular instrument, venue and interval | A Coinbase daily candle has an interval boundary and OHLCV fields. |
| Curves and cross sections | One coordinate within a dated set of comparable measurements | A Treasury par yield point needs a curve identity, observation date and tenor. An absent tenor remains missing. |
| Disclosed facts | A measure reported by an entity for an instant or reporting period | A filing can restate a prior quarter. Retain the reporting period, disclosure availability and version when a source is admitted. |

These are six classification choices, with no quota for how many contracts to implement. Tick trades and quotes, and events and state changes, are future categories. Defer new standard definitions and layouts for those families. Retain existing trades and events in the archive and verify their collection separately. A membership's effective interval or the time of a revision can still be recorded on the corresponding fact.

Start with a consumer question. Use Kimball dimensions and measures and the
Tidy Data rule of one observation per row. Similar inputs may serve different
questions. Use views or derived datasets for later combinations and splits.
Group definitions by economic category in `config/datasets/<category>.yaml`.
Use region and dataset ID as successive keys. Parent directories are optional.
Keep display names and descriptions in `docs/datasets/descriptions.yaml`.
Declare each dataset's frequency, business key, fields and units. Reference
`config/fields.yaml` explicitly where appropriate. Document source evidence in
`docs/source_matrix.md`. Rebuild the dictionary using
`uv run python scripts/generate_dataset_dictionary.py > docs/datasets/index.md`.
Keep release time null when absent. A verified ALFRED date can support a daily
cutoff. Use first capture otherwise.

A hundred industry indexes with equivalent daily point semantics can share a contract and have separate rows in a domain reference dataset. A second provider can reuse that contract with a source mapping after checking index identity, units, calendar, return methodology and revision semantics. Constituent weights introduce a member identity and effective period, so they require a separate admission decision. If an incoming source conflicts with the contract, retain the raw evidence and block standard publication until a mapping correction, schema migration or separate dataset is reviewed. Field changes (including nullable additions), key, unit and frequency changes produce a new schema hash. Review semantic changes separately. Test old files and readers. A corrected observation creates a data revision under the existing contract when its definition is unchanged.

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

Follow the [R2 acceptance procedure](../../operations.md#r2-acceptance)
with the configured writer, then verify report access with the reader.
Repeat the corresponding check after rotating a credential and before
revoking the old token.

## R2 layout and recovery


Use these four key prefixes for collection and publication. Source payloads and normalized datasets have different identities, and a collection run may contribute to more than one release.

    raw/{provider}/{resource}/ingest_date=YYYY-MM-DD/{run_id}/{sha256}
    standard/{dataset_id}/schema={schema_id}/{optional_partition_path}/{sha256}.parquet
    catalog/{dataset_id}/releases/{release_id}.json
    catalog/{dataset_id}/schemas/{schema_id}.sha256
    catalog/{dataset_id}/latest.json
    catalog/registry/{reference_version}.json
    ops/runs/{run_id}/report.json
    ops/checkpoints/{stream_key}.json
    ops/migrations/{snapshot_id}/report.json

Name the resource once in the provider integration and refer to it from the
mapping. Archive each response before parsing, including malformed data.
Preserve sanitized request parameters, UTC capture time, resource, hash and
parser version. Retain the original keys and digests of older archives.

Choose standard partitions per contract from measured volume, expected reads and typical backfills. For example, a January trading bar backfilled in December lands in December's raw prefix and may land in January's year/month standard partition. A small reference dataset can omit the partition path entirely; a sparse observation series may use year only. Record the layout and file bounds in the manifest. A layout change does not by itself change a logical contract. Readers use the manifest for their selected release, including historical layouts. Keep run reports and mutable checkpoints outside the data catalog.

For example, `catalog/us_overnight_rates/latest.json` contains `{"release_id":"run-20261211-001","manifest_key":"catalog/us_overnight_rates/releases/run-20261211-001.json","schema_version":1}`. Readers resolve that immutable manifest once per request. Publish a complete manifest only after verifying referenced file hashes and schemas. Serialize all publishers, including manual CLI writers, using a tested lock or compare-and-swap mechanism. Prove the chosen mechanism against the configured S3-compatible backend before enabling concurrent writers. GitHub workflow concurrency alone does not serialize local processes.

On retry, reuse stable task keys and compare payload hashes. Leave the prior pointer active on failure. Recovery selects a previously verified manifest and updates the pointer under the same publication guard. Keep PostgreSQL dumps and raw archives until the owner accepts reconciliation; restore the prior runtime configuration and resume the old collector if cutover fails.

## Concrete execution and validation


Run commands from the repository root. Install with `uv sync --frozen`, then establish a baseline with `uv lock --check`, `uv run ruff check .`, `uv run pyright`, and `uv run pytest -m "not integration"`. For database checks, run `docker compose up -d postgres`, `uv run asset-data db upgrade`, `uv run asset-data registry sync`, and `uv run pytest -m integration` with a disposable database configuration. Each command must exit successfully; record actual counts rather than assumed totals.

Tasks below name the implementation files and focused tests. Before Task 7 renames entry points, expose scheduler commands under `asset-data`; introduce `quant-data` with the rename and compatibility wrappers. Scheduler persistence in R2 must store task attempts, next eligible retry, and the last published checkpoint. Persist per-run reports in R2 and expose summaries and sanitized logs in Actions. When publication succeeds but checkpoint persistence fails, recovery must detect the existing release by task key before retrying publication.

Continue on `agent/quant-data-migration` for PR #12. Verify changes on this
branch, keep CI and the owner review current and leave merging to the owner.
Tasks 2 and 3 describe existing safeguards to regression-test as mappings
change. Earlier passing fixtures remain useful without closing live checks.

### Task 1: Classify and admit datasets using source samples


1. Use `tests/unit/test_mappings.py`, `tests/unit/test_architecture.py` and
   `tests/unit/test_dataset_contracts.py`.
   Require collection for both datasets to resolve source fields without
   `config/instruments.yaml`. Exercise the SQL loader separately.
   Reject duplicate dataset IDs, missing required fields, unsupported units,
   explicit YAML versions, unknown regions and ambiguous source codes or tenor mappings.
2. Extend `src/asset_data/metadata/references.py` to read grouped
   `config/mappings/rates.yaml` using the [mapping example](#source-mappings).
   Resolve the current definition through `DatasetRegistry.get_dataset(dataset_id)`.
   Use `fields` for direct column mappings, `series` for provider codes and
   `table` for source tables. Preserve request parameters and source priorities.
   Resolve shared fields only where the definition references them.
3. Validate the category and region keys in `metadata/registry.py` against the
   categories `stocks`, `indices`, `commodities`, `options`, `rates`, `fx` and
   `economy` and the regions `cn`, `us`, `apac`, `europe`, `em` and `global`.
   Derive the dependency list and field origins for the dictionary from the
   mappings, domain references and processing rules. Keep descriptions outside
   the schema. Do not maintain a second list of dependencies.
4. Replace the collection, schedule, release and reader dependencies on the
   global instrument file. Preserve the SQL import path and old reference
   snapshots until their consumers move. Store equity universes and bond terms
   as domain data. Retain the v1 `instrument_id` and business keys.
5. Run `uv run pytest tests/unit/test_mappings.py tests/unit/test_architecture.py tests/unit/test_dataset_contracts.py tests/unit/test_registry.py`.
   Regenerate the dictionary, check the source of each public field and read
   an earlier v1 release. Commit the mapping loader and its tests together.

#### Source mappings


The [active configuration](../../../config/mappings/rates.yaml) uses Treasury
tables and two SOFR series. The New York Fed request fetches all reference rates.
The mapping retains code `525` and selects SOFR by `rate_type`. The current priorities
are 1 for Treasury and the New York Fed and 20 for FRED.

The following **comparison only** excerpt uses the legacy priorities
and six tenors. The current schedule covers five Treasury tenors
and no FRED curve job. `fields` maps output names to input fields. `units`
describes the inputs. The dataset definition supplies the target units.

    us_treasury_par_yield_curve:
      sources:
        fred:
          resource: series_observations
          priority: 1
          fields: {observation_date: date, yield_pct: value}
          units: {yield_pct: percent}
          series:
            DGS3MO: {tenor: 3M}
            DGS2:   {tenor: 2Y}
            DGS5:   {tenor: 5Y}
            DGS10:  {tenor: 10Y}
            DGS20:  {tenor: 20Y}
            DGS30:  {tenor: 30Y}
        us_treasury:
          resource: daily_treasury_yield_curve
          priority: 20
          fields: {observation_date: NEW_DATE}
          units: {yield_pct: percent}
          table:
            value_field: yield_pct
            columns:
              BC_3MONTH: {tenor: 3M}
              BC_2YEAR:  {tenor: 2Y}
              BC_5YEAR:  {tenor: 5Y}
              BC_10YEAR: {tenor: 10Y}
              BC_20YEAR: {tenor: 20Y}
              BC_30YEAR: {tenor: 30Y}

For a 10Y point, read FRED's `value` for `DGS10` or Treasury's `BC_10YEAR`
into `yield_pct`. Keep both provider histories. At the requested cutoff,
select the eligible source with the lowest priority number.

### Task 2: Implement R2 raw storage, Parquet partitions, and release catalog


Use `src/asset_data/storage/object_store.py`, `storage/writes.py`,
`storage/parquet.py` and `release/catalog.py`. Preserve the following
interfaces as the source references change.

- `ObjectStore.get(key: str) -> StoredObject` returns verified bytes and metadata from the same read.
- `ObjectStore.put(key: str, body: bytes, *, metadata: Mapping[str, str] | None = None) -> ObjectMetadata` creates or overwrites an object.
- `ObjectStore.put_if_absent(key: str, body: bytes, *, metadata: Mapping[str, str] | None = None) -> ObjectMetadata` raises `WriteConflict` if the key already exists.
- `ObjectStore.replace(key: str, body: bytes, *, expected_etag: str, metadata: Mapping[str, str] | None = None) -> ObjectMetadata` raises `WriteConflict` if the key is missing or its ETag differs.
- `ObjectMetadata` contains the key, the opaque `etag` and metadata including the computed SHA-256 digest. `StoredObject` adds the object body.
- `ReleaseCatalog.publish(dataset_id: str, release: DatasetRelease, *, expected_etag: str | None = None) -> None`
- `ReleaseCatalog.resolve(dataset_id: str, release_id: str | None = None) -> DatasetRelease`
- `DatasetRelease` lists immutable file keys, SHA-256, row count, date bounds, contract ID and version, file partition values and layout, source runs, quality report, and per-source outcomes/freshness.

1. Run `uv run pytest -q tests/unit/test_release_catalog.py::test_failed_publish_preserves_previous_release`.
   Inject a failure immediately before advancing the pointer. Require the
   previous release to remain readable.
2. Repeat the fault with a changed source mapping. Check that the old release
   still selects its original source and the failed attempt leaves no checkpoint.

3. Test all four operations on both backends. Verify that `write_immutable` accepts identical retries, rejects changed bytes and never overwrites an existing object. Check that reads detect a digest mismatch.
4. Drive the Parquet writer from the admitted contract. Test an unpartitioned small dataset and a year/month policy for bars. Backfill an earlier observation and verify its raw and standard keys use ingestion and trading dates respectively. Repartition a later release and read both old and new releases by manifest.
5. Test manifest-first publication: upload files and manifest, validate them, then update `latest.json`; injected failure before pointer update leaves the previous release resolvable.
6. Keep unit tests on a local S3-compatible backend. Run the private R2 probe separately before connecting the collector.
7. Implement conditional pointer updates against the previously observed object version. Have two writers start from the same release. Only one may advance the pointer. The losing writer must reload the new manifest and preserve its unchanged partitions before retrying.
8. Run `uv run pytest tests/unit/test_object_store.py tests/unit/test_release_catalog.py tests/unit/test_parquet_layout.py`; all pass.
9. Commit any required fixes with their regression tests.

### Task 3: Build config-driven scheduling and GitHub Actions runner


Check `src/asset_data/pipeline/planner.py`, `pipeline/state.py`,
`pipeline/runtime.py`, `cli/collection.py`, `config/schedules.yaml` and
`.github/workflows/collect-data.yml` against the following behavior.

- `plan_due_jobs(now: datetime, schedules: Sequence[DatasetSchedule], state: ScheduleState) -> SchedulePlan`
- `SchedulePlan` contains due, waiting, skipped, and retry jobs with a reason and stable task key.
- Stable task key: `provider_id/dataset_id/instrument_id/target_period`; checkpoint advances only after the corresponding data release is published.

1. Run `uv run pytest -q tests/unit/test_schedule_state.py::test_published_job_recovers_checkpoint`.
   Fail a checkpoint after publication and retry with a fixed clock. Require
   one publication and a repaired checkpoint.
2. Repeat with a new mapping deployed between attempts. Recover the original
   publication from its task key before resolving a fresh mapping.

3. Test DST transitions, exchange holidays, not-yet-published data, missed hourly invocations, retry deadline, and duplicate invocation with a fixed clock.
4. Support schedule configuration for timezone, calendar, earliest check, polling interval, retry delays, deadline, bounded lookback, and release window.
5. Use `asset-data schedule preview --now <ISO-8601>` to show due/waiting/skipped/retry jobs and reasons without network or storage writes. Task 7 introduces the `quant-data` entry point.
6. Verify the hourly UTC trigger and manual dispatch default to
   `uv run python scripts/verify_r2_pipeline.py` under `fixtures/schedule/`.
   Run the script with `--offline` for in-memory verification. Check that
   `asset-data schedule run` rejects both test flags and reports missing
   R2 credentials. Roll back the workflow and CLI together if needed.
7. Keep only admitted rates in the first-edition schedule. Compare other market and crypto jobs against the old collector before migrating their schedules. Keep calendar calculations shared and internal.
8. Use `asset-data schedule run --now <ISO-8601>` to execute eligible jobs. Store attempts, next retry, checkpoints and reports in R2. In Actions, show counts by status and the R2 report key in the run summary. Prove the workflow first with fixture jobs before connecting live sources in Task 4.
9. Run `uv run pytest tests/unit/test_schedule_planner.py tests/unit/test_schedule_state.py tests/unit/test_cli.py tests/unit/test_verify_r2_pipeline.py`; all pass.
10. Commit schedule changes only for the accepted feeds.

### Task 4: Collect US rates and test file ingestion with synthetic samples


1. Extend `tests/unit/test_collection_service.py` with a Treasury table and
   FRED responses for the same date. Require both provider histories, correct
   tenor and percent units, a missing tenor left absent and visible partial
   failure. The current PR lacks the five FRED curve mappings. Test 20Y
   separately using `DGS20` and `BC_20YEAR`. They add 2,863 historical rows
   for a proposed 14 pairs and 39,257 rows across both datasets before filtering.
   EFFR (legacy FRED code `DFF`) and IORB await separate admission.
2. In `src/asset_data/providers/` and `release/archive.py` capture each HTTP
   response or file before parsing. Replay from its manifest offline. Cover
   malformed files, failed archive writes and repeated imports in
   `tests/unit/test_file_import.py`. Use only synthetic Wind samples.
3. In `process/parsers/` and `process/normalize.py` apply field names, types,
   time zones, missing markers, units and dimensions. Map SOFR from FRED
   `SOFR` and NY Fed `525` to `rate_pct` on the effective date. Preserve
   both observations when values differ. Test mapping replay after a config
   change. When admitting a calculated dataset later, pin all upstream release
   IDs and calculation versions and enforce the same validation and publication
   rules. Test that a changed upstream pointer cannot change a replay.
4. Compare selection policies. The legacy loop collected every mapping.
   In the snapshot FRED ranked 1 for all six tenors and SOFR, Treasury and
   NY Fed ranked 20. The PR uses official sources first, with FRED only for
   SOFR. Reproduce the restored SQL ranking first. Report affected dates,
   values and historical cutoffs under both policies for owner review before
   changing defaults. Never rewrite the old ranking in a pinned release.
5. Use `validate/` and `pipeline/` to exclude quarantined batches, retain
   warnings in `quality_flags`, record missing ranges and keep the last
   successful timestamp per source. Deduplicate identical repeats under the
   same source key and retain changed observations as new versions.
6. Run `uv run pytest tests/unit/test_collection_service.py tests/unit/test_file_import.py tests/unit/test_quality.py tests/unit/test_schedule_state.py`.
   Verify an offline schedule can publish either dataset independently and
   recover a failed source. Commit parser and collection changes with fixtures.

### Task 5: Verify the direct R2 dataset client


1. In `tests/unit/test_dataset_client.py` pin an old v1 release, then change
   mappings and publish a correction. Require the old fields, units, selected
   source and values to survive. Test the day before and day of first capture,
   a verified daily vintage, a later revision and a rollback.
2. In `src/quant_data_client/client.py` resolve the manifest once per dataset.
   Read the pinned schema and source references, prune files by bounds and
   apply quality and availability before revision and priority selection.
   `get_dataset(dataset_id, version=..., vintage=...)` checks the rates format
   and applies a UTC day cutoff. Supply `release_id` to the client
   to reproduce the snapshot. Keep one ID per dataset in joint analyses.
3. Keep `src/asset_data_client/` available for SQL queries during migration.
   Use legacy client and API tests to verify field order, freshness, history
   and source selection. Do not introduce a web service.
4. Run `uv run pytest tests/unit/test_dataset_client.py tests/unit/test_client_compat.py`.
   Install the wheel outside the checkout and run the dictionary example
   against both saved releases. Commit the reader and compatibility tests.

### Task 6: Migrate PostgreSQL and raw archive data


**Start with historical recovery.** Run steps 1–4 on disposable fixtures
before changing the pilot. Repeat the inventory and restoration checks on
the owner's matching backup and staged archive in step 6. Use `scripts/migrate_postgres_to_r2.py`, `tests/migration/test_postgres_export.py`
and `tests/migration/test_migration_reconciliation.py`. Keep all inputs private.

1. Reproduce the omitted TRACE trades using the snapshot's migrations
   `0002`–`0006`, `storage/schema.py` and `trace/service.py`. Test both
   `0001` and `0006` restores. Require the two trades and their file references
   to survive. Add negative cases for an unknown table, an extra column, a
   missing object and a changed value with an unchanged row count.
2. Before export and verification, inspect the restored database catalog in a
   consistent read-only snapshot. Compare schemas, base tables, columns, types
   and keys with the supported migration versions. Include `metadata`, `ops`,
   `raw` and `canonical`. Record any explicitly excluded administrative objects.
   Fail on unexplained differences before writing or accepting a report.
   Discover coverage from the source independently of the exporter.
3. Take a consistent dump and matching `data/raw` copy. Restore the dump to
   an isolated database. Record the schema revision, row counts, per-provider
   date ranges, file inventory and hashes. Preserve every SQL row including
   duplicates, superseded and quarantined versions. Verify every file and
   resolve references from payloads, trades and filings. Report unreferenced
   files and preserve them. Keep an archive-only path usable even if a
   standard mapping is unresolved.
4. Restore the staged archive into a second empty environment. Compare tables
   and rows in both directions by key and typed value, including multiplicity,
   timestamps, quality, metadata and links. Compare file paths and SHA-256
   digests. Run `uv run pytest tests/migration` and commit the archive fix
   when all negative cases block acceptance and both schema versions restore.
5. Reconcile standard eligibility separately. Classify every historical row
   as eligible, quarantined, outside scope or unresolved. Block promotion on
   unresolved mappings or time evidence. For eligible rates compare every
   provider key, version, value, unit, current selection and revision with SQL.
   Test historical reads at each visibility change and immediately before it.
   Explain repeated captures separately from actual revisions. Samples may
   help diagnose differences. Require full comparison for acceptance.
6. Rehearse in a fresh staging prefix with `ASSET_DATA_DATABASE_URL` pointing
   to the isolated restore, `RAW_ROOT` set to its matching copy and `PREFIX`
   set to a unique `staging/NAME`. Run the commands below in order. Repeat
   steps 3–5 with this snapshot and the objects written by the second command.
   Require successful exits, no unexplained differences, identical write and read-only
   reconciliation reports and unchanged production pointers.

       uv run python scripts/migrate_postgres_to_r2.py --dry-run --raw-root "$RAW_ROOT" --staging-prefix "$PREFIX"
       uv run python scripts/migrate_postgres_to_r2.py --raw-root "$RAW_ROOT" --staging-prefix "$PREFIX"
       uv run python scripts/migrate_postgres_to_r2.py --verify-only --raw-root "$RAW_ROOT" --staging-prefix "$PREFIX"

7. Compare ongoing collection in parallel with the old jobs. For each provider
   and code record the replacement job, expected calendar, requested periods,
   missing dates, values, revisions, quality, freshness and failures. Cover
   holidays, delays and recovery. Keep uncovered jobs running. Retain reports
   and the separate acceptance decision for each consumer or feed.
8. After approval, pause only the affected writers, copy and verify the final
   delta, switch the approved readers and run a scheduled collection and
   pinned read. On failure restore the prior reader, pointers, checkpoints
   and schedule and replay the missed interval. Keep the old database, raw
   files and configuration intact. Update the runbook and commit the evidence
   summary without private data. Retire PostgreSQL runtime and CI dependencies
   only after full coverage, a tested rollback and explicit owner approval.

#### Legacy time and transformation checks


The snapshot's `adapters/fred.py` saved CSV reserialized by `fredapi`.
`client`, `series_id` and `include_vintages` alone cannot satisfy the current
`_alfred_request` check for `output_type=1` and a real-time window. Large
requests could fall back to current values. Match the archived payload, code,
date, value and `realtime_start` to the request and SQL version. Accept a
verified vintage only at its supported precision. Otherwise use the earliest
proven capture and report discrepancies. Keep `release_at` null when a calendar
date was merely converted to UTC midnight. Preserve the original SQL timestamp
in the archive. Label legacy FRED and Yahoo CSVs as client exports.

Twelve FRED mappings request `pc1` or `pch`. Preserve the parameters, frequency
and units so `BUSLOANS` levels, year-over-year and period changes remain
distinct. Processing maps a provider-supplied change directly. A locally
computed change requires an explicit derivation.

#### Reuse beyond the pilot


Port request settings, parsing behavior and fixtures from `atlanta_fed`, `bis`,
`cboe`, `china_macro`, `eia`, `fiscal_data`, `imf`, `oecd`, `ofr` and `yahoo`.
Declare `openpyxl` for IMF and Atlanta Fed collection. Replay captures offline
before comparing live results. Retain coverage of FRED, Treasury, NY Fed, ECB
and Coinbase. Review any historical feed outside the current taxonomy before
standard admission.

Use `trace/public_csv.py`, `models.py`, `analytics.py` and `sec_edgar.py`
to test trade cancellations and reversals, capped volumes, bond terms,
basket effective dates and SEC candidate filtering. Keep source trades,
reference data and calculated credit measures independently recoverable.
These checks protect existing work without adding first-edition datasets.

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

First-edition acceptance requires both US rates datasets to collect and publish
independently, including pinned and historical reads, late jobs, partial success
and safe rollback. Verify all legacy SQL rows and raw objects, then reconcile
eligible rate versions and queries before switching any readers. Legacy services
remain available for other assets. Live operation and cutover require owner acceptance.

## Revision note

On 2026-12-31 the grouped mapping loader replaced the active instrument file.
The PostgreSQL seed remains in the legacy registry package. The schedule,
standard schemas, source order and production deployment are unchanged.

Updated Task 2 to separate the four object store operations from retry and publication policies. Both the in-memory backend and the local S3 emulator passed the same conditional write tests.

Implemented the pre-cutover paths on the migration branch and recorded the fixture, dump-restore and installed-client evidence. GitHub listed only the bot pull request environment during this rehearsal. The staging workflow and production naming milestones require owner-side setup and acceptance.

Added R2 subscription, private staging bucket setup, scoped writer and reader credentials, GitHub Actions environment wiring and a disposable staging probe on 2026-12-11. These instructions define the operator handoff for Tasks 2 and 3. Live provisioning and verification remain pending.


Revised on 2026-12-11 to replace the fixed five-schema inventory with a six-family classification, evidence-based contract admission and dataset-specific R2 layouts. The scheduled publication and direct-reader tasks now share these semantics. The two future families have roadmap scope only.

Previously revised on 2026-12-11 to combine the Superpowers task format with the owner's selected ExecPlan tracking rule. Each task identifies a failing test, the behavior that makes it pass, and a verification command. Current milestone status is recorded in Progress.

Revised on 2026-12-29 to align the pre-cutover modules, domain views and migration eligibility with the owner's architecture. Package and directory renames remain in Task 7.


Revised on 2026-12-31 for the v2 rates columns. Rebuild under a fresh prefix
so existing v1 snapshots retain their original schemas and source history.

Revised on 2027-01-01 to derive schema identity in Python. Test
`tests/unit/test_parquet_layout.py` and `tests/unit/test_architecture.py`
with `uv run pytest`. Check for eight hexadecimal digits on new file keys
and a rejected append on a hash mismatch. Retain old objects for rollback.

Revised on 2027-01-01 to keep sample responses and simulated clocks outside
production. Review R2 commands in `cli/collection.py`.
Keep PostgreSQL command names stable in `cli/legacy.py` until cutover.

Revised on 2027-01-02 to make the operations runbook the single R2 acceptance
procedure. Use the shared CLI configuration checks for manual and scheduled
collection. A successful local simulation leaves the real bucket check open.

Revised on 2027-01-02 to group R2 entry points by how work is selected.
Use `uv run asset-data manual collect --help` for explicit date ranges
and `uv run asset-data schedule --help` for scheduler operations.
