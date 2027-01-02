# Operations Runbook

## R2 acceptance

Complete these checks before the first live write and after changing the
endpoint, bucket or credentials. Keep scheduled collection in its default
`fixture` mode during verification. Both `manual collect` and `schedule run`
can write to the configured bucket root as soon as credentials are present.

1. Use a private bucket with a writer scoped to that bucket. Set
   `ASSET_DATA_R2_ENDPOINT_URL`, `ASSET_DATA_R2_BUCKET`,
   `ASSET_DATA_R2_ACCESS_KEY_ID` and `ASSET_DATA_R2_SECRET_ACCESS_KEY` in the
   environment or ignored `.env`. Keep a separate read-only credential for
   checking the result. Run `uv sync --frozen` from the checkout.
2. Replace `EXPECTED_BUCKET` with the exact bucket name you intend to test.
   Run `uv run python scripts/verify_r2_staging.py EXPECTED_BUCKET`. The probe
   checks the configured name, writes and reads a disposable object, updates
   it with the current ETag, verifies that the stale ETag is rejected and
   deletes the probe. Require exit code zero and the expected bucket name.
3. Run `uv run python scripts/verify_r2_pipeline.py` twice with the same
   settings. It uses recorded responses and reads back the reports and releases
   under `fixtures/schedule/`. A fresh prefix should publish two datasets
   (five July 1 Treasury yields and the June 30 SOFR observation). A repeat
   should skip both and produce a new report. An already verified prefix may
   skip both on the first run. The optional `--offline` check uses memory
   and cannot verify R2.
4. With the reader credential, open each printed `bucket` and `object_key`
   and compare the report's run ID and status counts to the command output.
   Record the bucket, report keys and outcome without secrets. If any check
   fails, keep live writers paused, correct the endpoint, access or storage
   issue and repeat the checks.

For [GitHub Actions](../.agent/shared/docs/GITHUB_ACTIONS.md#staging-collection),
confirm a sample run in the target environment and check its report with the
reader. Set the FRED secret and switch `COLLECTION_MODE` to `live` only when
ready. Switch back to `fixture` to stop future live runs. Live schedule reports
use `ops/runs/{run_id}/report.json` at the bucket root.

## Rehearse a historical migration

Restore a PostgreSQL 16–18 dump into a disposable database and unpack the matching
raw archive on the same host. Set `ASSET_DATA_DATABASE_URL` in the environment or
ignored `.env` to that restore, using an account with SELECT on the legacy tables
and read views. The URL uses the `postgresql+psycopg://` scheme. The source is
opened in one repeatable-read, read-only transaction. Point `--raw-root` at the
directory containing the provider subdirectories, for example `/restore/data/raw`.

For the write rehearsal, use the private staging bucket verified through
[R2 acceptance](#r2-acceptance).

```bash
umask 077
uv run python scripts/migrate_postgres_to_r2.py --dry-run \
  --raw-root /restore/data/raw --staging-prefix staging/rehearsal-01 > reports/dry-run.json
uv run python scripts/migrate_postgres_to_r2.py \
  --raw-root /restore/data/raw --staging-prefix staging/rehearsal-01 > reports/staged.json
uv run python scripts/migrate_postgres_to_r2.py --verify-only \
  --raw-root /restore/data/raw --staging-prefix staging/rehearsal-01 > reports/verified.json
```

Dry runs need only PostgreSQL and the local archive. They build the standard
files and exercise pinned reads in memory. The write and verify commands use
the same code revision, frozen dependencies and restore. Keep their reports
private with the dump. They contain object inventories and sampled source
values. A zero exit means all comparisons passed. A nonzero exit requires
inspection of missing references, discrepancies and failed samples before cutover.

The export keeps every column of each registry, canonical, raw manifest and
operations table in primary-key order as content-addressed JSON Lines chunks
under `legacy/`. Decimal, UUID and date/time columns use their exact string
representations. The exporter reads every chunk back and checks its bytes
against the SQL snapshot. Each raw object's digest is checked against the
decompressed archived bytes. The archive retains every original SQL identity,
version number and quality status, including rejected records.

Only `valid` and `warning` versions of the five Treasury tenors and SOFR enter standard Parquet. A dataset with no
eligible versions has an archive and reconciliation results but no release or
latest pointer. Each release pins its v2 contract and a registry retaining the
restored provider selection priorities. Matching admitted symbols receive
contract annotations. Eligible rows without a compatible definition block
reconciliation.

Upgrade the reader before switching to v2. Rebuild and reconcile both datasets
under a fresh prefix. Keep the v1 prefix for pinned reads and rollback. A v2
writer cannot append to a v1 history.

For every snapshot without an official vintage the exporter checks that the
later of SQL `available_at` and `valid_from` falls on the UTC ingestion date.
A mismatch blocks publication, including when a transaction crosses midnight.
Review the archived row identified in the discrepancy before retrying.

The legacy FRED adapter sometimes set an official vintage from the
`realtime_start` in an ordinary response. The migration checks the archived
request for the matching series, ALFRED output type and realtime window.
An unsupported official-vintage claim blocks publication and identifies the
source symbol and payload. Other assets, including the S&P 500, remain
in the SQL archive. The canonical table reports count their versions in
`out_of_scope_versions`.

The report lists table counts, chunk hashes, raw keys and digests, and dataset
release IDs. Each table's `verified_rows` counts rows in byte-matched chunks
and must equal `count`. Dataset `business_keys` and `versions` cover the SQL
history of each admitted dataset. Compare `eligible_business_keys` and `eligible_versions` with
`staged_business_keys` and `staged_versions`, respectively.

For every eligible version, `versions_by_key` checks the reader's version
number, values, quality and current flag. Reader numbering omits excluded
versions within each provider and business key. For example, if SQL version
2 is quarantined, SQL versions 1 and 3 appear as reader versions 1 and 2.
The `current` check compares the pinned reader's selected provider and version
against the SQL read view for every logical key. If excluding a quarantined
current version exposes an older value absent from the SQL view, staging
stops. Both checks report the full mismatch count and identify up to five
example keys on failure.

The exporter also samples up to five instrument/date pairs per dataset,
prioritizing multiple providers and revisions. Series checks compare current
values, revision histories and point-in-time results around availability
boundaries against the SQL read views.
Compare the two expected/actual values in any failed sample. For full source
lineage, join an archived canonical row's `raw_payload_id` to `raw.payloads`
in the export, then locate the raw key using its source, dataset, UTC fetch date,
run ID and SHA-256. Successful reports are also stored at
`ops/migrations/<snapshot_id>/report.json` inside the staging prefix.

A rerun against the same backup and prefix verifies or reuses immutable objects.
Use a fresh `staging/NAME` for a changed snapshot or when upgrading from an
earlier exporter. This revision pins contracts in immutable manifests and
separates archive and eligible counts in reports. The write mode can fill in
missing immutable objects after a failed attempt. Verify-only reads the staged
bytes and release pointers without repairs. Preserve earlier successful
rehearsals and the original dump/raw pair while investigating discrepancies.

## Collect a rates feed

Complete [R2 acceptance](#r2-acceptance) before running these live examples.
Use separate credentials for the legacy service. The manual and scheduled
commands return 20 for configuration errors and 40 for failed collection.
A schedule that both publishes and fails jobs returns 10.

```bash
uv run asset-data manual collect --provider ny_fed --resource reference_rates \
  --start 2026-07-01 --end 2026-07-02
uv run asset-data manual collect --provider us_treasury --resource daily_treasury_yield_curve \
  --start 2026-07-01 --end 2026-07-02
```

Manual collection includes both dates and leaves schedule checkpoints unchanged.
Use `uv run asset-data schedule run` to publish due jobs and advance checkpoints.

Each resource uses the endpoint in [providers](../config/providers). The Treasury
request collects all mapped tenors. FRED SOFR captures now use `raw/fred/SOFR/`.
The legacy `--instrument` option remains available for a single mapped series.
Use only one selector per command.

Schedule state is keyed by `provider_id/dataset_id/resource_id`. A new key starts
at the current target. Pause old writers and reconcile any outstanding gaps with
manual date-range collections before resuming. Keep prior checkpoints and pinned
archives for rollback. Never copy one tenor's checkpoint to the whole curve.

Each command prints the dataset ID, release ID and report key. A run report
records each source's attempt in that run. Release outcomes track the most
recent status per stream. A failed historical replay therefore leaves a newer
successful status intact. Repeat receipts retain their run and report references
in case a late correction turns a repeat into a separate version.

If a late capture would duplicate an already published transition, the collector
reports a conflict and leaves the current release usable. Reconstruct the
affected history in staging from the verified release preceding both captures.
Replay the archived inputs in capture-time order and compare pinned reads
before selecting the corrected release.

### Investigate a capture without publishing

Each new collection report lists per-source `quality_findings` with row identity,
timestamps, rule IDs, severity, messages and context. Use these details to
investigate warnings and quarantines. A rejected batch stays out of the release.

From a run report, select one entry in the source's `raw_manifests` list.
Use an object store opened at the same prefix as the collector. The following
calls read and verify existing objects without contacting the provider.

```python
from asset_data.pipeline.sources import replay_source
from asset_data.release.archive import read_archive

manifest, payload = read_archive(store, manifest_key)
records, missing = replay_source(store, manifest_key)
```

The first call works for unexpected response formats and unsuccessful HTTP
responses. The second runs the matching parser against a successful response
using the archived source mappings. Older captures without a pinned mapping may
require the original configuration. Replay only returns parsed records and
gaps. A corrected release still goes through validation and publication.

## Owner cutover and rollback

1. Scope the cutover to the two US rates datasets. Keep the legacy service
   available for other assets. Pause writers for a consistent backup. Record the legacy
   runtime configuration, last successful runs, code revision and previous
   production release IDs. Back up PostgreSQL and the raw directory together.
2. Restore the final dump and matched raw volume. Repeat the dry run, staging
   export and verification under a fresh prefix. This full snapshot captures
   all changes since the rehearsal, including revisions and failed runs.
3. Have the owner accept the final inventory and pinned-reader comparisons.
   Prepare a separate private production bucket with separate credentials.
   Copy verified raw and legacy objects, standard files, registry snapshots
   and the report under their relative keys into the empty production namespace.
   Preserve SHA-256 metadata and read the objects back. For each reported
   dataset, load its pinned staging manifest and publish that manifest with
   `ReleaseCatalog(production_store).publish(dataset_id, release)`. This
   verifies the files and conditionally installs the production pointer.
   Keep writers paused until every accepted dataset resolves.
4. Point downstream read-only credentials and the scheduled writer at the
   accepted production bucket. Run one scheduled collection. Inspect the run
   report, source outcomes and checkpoint. Read both the fixed migration
   release and the new release for the same instrument/date, and record both
   release IDs. [Staging collection and scheduler recovery](../.agent/shared/docs/GITHUB_ACTIONS.md#staging-collection)
   and [direct reader examples](downstream_access.md) describe these checks.
5. If checks fail, stop the new publishers, restore the saved legacy runtime
   and reader configuration, and resume the old collector from its PostgreSQL
   checkpoint. Retain the database, raw volume, R2 objects and reconciliation
   evidence. For a release-level rollback within an accepted R2 deployment,
   read the current ID and use the guarded recovery operation below. A competing
   pointer update requires rereading the current manifest before deciding to retry.

```python
from asset_data.settings import get_settings
from asset_data.storage.catalog import ReleaseCatalog
from asset_data.storage.object_store import S3ObjectStore

catalog = ReleaseCatalog(S3ObjectStore.from_settings(get_settings()))
catalog.recover("us_overnight_rates", "KNOWN_GOOD_RELEASE_ID", expected_release_id="CURRENT_RELEASE_ID")
```

Keep writers paused while reconciling the scheduler checkpoints for the
restored release. The repair requeues tasks present only on the abandoned
release history and can be repeated before resuming writers.

```bash
uv run asset-data schedule repair --dataset us_overnight_rates \
  --from-release CURRENT_RELEASE_ID --restored-release KNOWN_GOOD_RELEASE_ID
```

The legacy service, PostgreSQL CI coverage, compose service, and database client
remain available through owner acceptance. The migration tests exercise a fresh
PostgreSQL database on a disposable server and an S3-compatible test store.
Use `uv run pytest tests/migration` for those checks. The fixture reads an
explicit `MIGRATION_TEST_ADMIN_URL`, a configured `ASSET_DATA_DATABASE_URL`,
or starts PostgreSQL with Testcontainers. Use a disposable server with database
creation privileges when providing a test URL. Storage and reader fixture
tests also run in the regular unit suite.

## Legacy PostgreSQL operations

The legacy `registry validate` and `registry sync` commands use the
[frozen SQL seed](../src/asset_data/registry/postgres_seed.yaml) and provider
settings. Use sync only when initializing the old collector. Never sync a
restored database before export. The exporter reads its actual instruments,
codes and priorities and checks them against the
[active dataset mappings](../config/mappings/rates.yaml) for publication.
Changing the SQL seed cannot enable an R2 feed.

## 初始化

```bash
docker compose up -d postgres
UV_PROJECT_ENVIRONMENT=venv uv sync --frozen
UV_PROJECT_ENVIRONMENT=venv uv run asset-data db upgrade
UV_PROJECT_ENVIRONMENT=venv uv run asset-data registry validate
UV_PROJECT_ENVIRONMENT=venv uv run asset-data registry sync
```

先执行来源健康检查，再做小范围回填：

```bash
UV_PROJECT_ENVIRONMENT=venv uv run asset-data sources verify --provider us_treasury --provider ny_fed
UV_PROJECT_ENVIRONMENT=venv uv run asset-data backfill --instrument RATE_US_TSY_10Y --start 2026-01-01
```

## 调度

将 `scripts/cron.example` 中的命令安装到目标主机；或者加载
`scripts/com.crossasset.collect.plist`。采集程序无常驻服务，所有状态保存在 PostgreSQL。

退出码：

| Code | 含义 |
|---:|---|
| 0 | 全部成功 |
| 10 | 部分成功 |
| 20 | 配置/凭据错误 |
| 30 | 阻断级质量错误 |
| 40 | 来源/网络错误 |
| 50 | 内部错误 |

## 排障与补跑

```bash
UV_PROJECT_ENVIRONMENT=venv uv run asset-data runs show --run-id <run-id>
UV_PROJECT_ENVIRONMENT=venv uv run asset-data quality check --run-id <run-id>
UV_PROJECT_ENVIRONMENT=venv uv run asset-data retry --run-id <run-id>
UV_PROJECT_ENVIRONMENT=venv uv run asset-data collect --instrument <canonical-id> --as-of YYYY-MM-DD
```

检查 `ops.ingestion_items` 的 `error_type/error_message`，再用 `raw.payloads.storage_uri`
定位原始响应。日志不得包含 API Key；运行环境应对 `.env` 和数据库密码使用主机凭据系统。

## 备份和恢复

每日使用自定义格式备份，并单独备份 raw volume：

```bash
pg_dump --format=custom --dbname="$ASSET_DATA_DATABASE_URL" --file=asset_data.dump
tar -czf raw-archive.tgz data/raw
```

恢复演练：

```bash
createdb asset_data_restore
pg_restore --clean --if-exists --dbname=asset_data_restore asset_data.dump
```

恢复后运行 `alembic current`、registry validate、视图计数和最近一条数据追溯检查。原始文件
和数据库 manifest 必须作为同一备份批次保留。

## 升级

依赖升级必须使用 `uv lock --upgrade-package <name>`，随后运行全部单元、合约和集成测试。
数据库升级先备份，再运行 `asset-data db upgrade`；不得直接修改生产 schema。
